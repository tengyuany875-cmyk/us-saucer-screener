"""Causality, episode, selection, execution and local-review regression tests."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import types
import unittest
import numpy as np
import pandas as pd

from pullback_v2.core import Features, Detector, load_config, config_hash, select
from pullback_v2.evaluation import returns, block_ci
from pullback_backtest_engine import Series, outcome
from pullback_data import Sessions
from pullback_v2.storage import Reviews, immutable_snapshot, forward_eligibility


def fake(n=45):
    f=types.SimpleNamespace()
    f.dates=pd.bdate_range('2026-01-01',periods=n)
    f.positions=np.arange(n); f.c=np.full(n,100.); f.h=np.full(n,101.); f.l=np.full(n,99.)
    f.atr=np.full(n,2.); f.ema=np.full(n,100.); f.fast=np.full(n,99.5); f.slow=np.full(n,90.)
    f.q=np.ones(n,bool); f.common=np.ones(n,bool); f.scale=np.ones(n)
    f.context=lambda t:dict(Ticker='TEST',MarketDate=str(f.dates[t].date()),Price=float(f.c[t]),RS63=1.,ADV20=50000000.)
    return f


class V2CoreTests(unittest.TestCase):
    def setUp(self): self.config=load_config()

    def test_config_fingerprint_and_limit(self):
        a=config_hash(self.config); b=deepcopy(self.config); b['shallow']['age_max']+=1
        self.assertNotEqual(a,config_hash(b))
        with tempfile.TemporaryDirectory() as tmp:
            b['common']['maximum_selected']=21; path=Path(tmp)/'c.json'; path.write_text(json.dumps(b))
            with self.assertRaises(ValueError): load_config(path)

    def test_shallow_before_rebound_accepted_and_atr_frozen(self):
        f=fake(); f.h[20]=102.; f.l[21:24]=100.; f.c[21:24]=100.5
        d=Detector('TEST',self.config)
        d.step(f,21); rows=d.step(f,22)
        shallow=next(r for r in rows if r['Type']=='shallow')
        self.assertEqual(shallow['Stage'],'forming'); self.assertEqual(shallow['DepthATR'],1.)
        f.atr[23]=10.
        again=next(r for r in d.step(f,23) if r['Type']=='shallow')
        self.assertEqual(again['AnchorATR'],2.); self.assertEqual(again['EventID'],shallow['EventID'])

    def test_inactive_reappearance_same_event(self):
        f=fake(); f.h[20]=102.; f.l[21:26]=100.; f.c[21:26]=100.5
        d=Detector('TEST',self.config); one=next(r for r in d.step(f,22) if r['Type']=='shallow')
        f.c[23]=103.; d.step(f,23)
        two=next(r for r in d.step(f,24) if r['Type']=='shallow')
        self.assertEqual(one['EventID'],two['EventID'])
        self.assertIn('inactive',[r['To'] for r in d.transitions if r['EventID']==one['EventID']])

    def test_rebound_state_no_bonus(self):
        f=fake(); f.h[20]=102.; f.l[21:24]=100.; f.c[22]=101.5
        d=Detector('TEST',self.config); row=next(r for r in d.step(f,22) if r['Type']=='shallow')
        self.assertEqual(row['Stage'],'early_rebound'); self.assertIsNone(row['RR']) if row['TargetReference']<=row['Price'] else self.assertGreater(row['RR'],0)

    def test_new_high_does_not_resurrect_old_episode(self):
        f=fake(); f.h[20]=102.; f.l[21:25]=100.; d=Detector('TEST',self.config)
        first=next(r for r in d.step(f,22) if r['Type']=='shallow')
        f.h[23]=103.; self.assertFalse(any(r['Type']=='shallow' for r in d.step(f,23)))
        self.assertIn(first['EventID'],d.dead)

    def test_invalid_data_suspends_not_ends(self):
        f=fake(); f.h[20]=102.; f.l[21:25]=100.; d=Detector('TEST',self.config)
        d.step(f,22); f.q[23]=False; f.common[23]=False; self.assertEqual(d.step(f,23),[])
        self.assertIn('shallow',d.active)
        f.common[24]=False; f.slow[24]=101.; d.step(f,24); self.assertNotIn('shallow',d.active)

    def test_temporary_liquidity_failure_does_not_restart_episode(self):
        f=fake(); f.h[20]=102.; f.l[21:26]=100.; d=Detector('TEST',self.config)
        first=next(r for r in d.step(f,22) if r['Type']=='shallow')
        f.common[23]=False; d.step(f,23); self.assertIn('shallow',d.active)
        next_=next(r for r in d.step(f,24) if r['Type']=='shallow')
        self.assertEqual(first['EventID'],next_['EventID'])

    def test_deep_can_be_below_sma50(self):
        f=fake(); f.h[20]=104.; f.l[21:27]=99.; f.c[25]=99.; f.fast[25]=100.
        row=next(r for r in Detector('TEST',self.config).step(f,25) if r['Type']=='deep')
        self.assertFalse(row['SupportRecovered']); self.assertEqual(row['DepthATR'],2.5)

    def test_retest_requires_breakout_then_touch(self):
        f=fake(); f.c[20]=102.; f.h[20]=104.; f.l[20]=101.
        f.c[21:24]=101.; f.h[21:24]=102.; f.l[21:24]=100.8
        d=Detector('TEST',self.config); self.assertFalse(any(r['Type']=='retest' for r in d.step(f,20)))
        d.step(f,21); r=next(r for r in d.step(f,22) if r['Type']=='retest')
        self.assertEqual(r['AnchorLevel'],101.); self.assertEqual(r['AnchorATR'],2.)
        self.assertEqual(r['TargetReference'],104.)
        f.atr[23]=4.; r2=next(r for r in d.step(f,23) if r['Type']=='retest')
        self.assertEqual(r['EventID'],r2['EventID']); self.assertEqual(r2['AnchorATR'],2.)

    def test_global_limit_dedup_and_determinism(self):
        rows=[]
        for t in range(30):
            rows.append(dict(Ticker=f'T{t:02}',Type='shallow',EventID=f'e{t}',SupportRecovered=True,
                             SupportDistanceATR=.5,RS63=10.,ADV20=30000000.,Stage='forming'))
        rows.append({**rows[0], 'Type':'deep','EventID':'overlap','SupportDistanceATR':.1})
        result=select(rows); reverse=select(list(reversed(rows)))
        self.assertEqual([r['Ticker'] for r in result],[r['Ticker'] for r in reverse])
        self.assertEqual(len(result),30); self.assertEqual(sum(r['Selected'] for r in result),20)
        self.assertEqual(result[0]['Type'],'deep'); self.assertEqual(result[0]['Types'],['shallow','deep'])

    def test_missing_rs_sorted_last_not_filtered(self):
        rows=[dict(Ticker='A',Type='shallow',EventID='a',SupportRecovered=True,SupportDistanceATR=.1,RS63=float('nan'),ADV20=1e9),
              dict(Ticker='B',Type='deep',EventID='b',SupportRecovered=True,SupportDistanceATR=.3,RS63=-10,ADV20=2e7)]
        self.assertEqual([r['Ticker'] for r in select(rows)],['B','A'])

    def test_bootstrap_deterministic_and_zero_days(self):
        x=pd.DataFrame({'MarketDate':['2026-01-01','2026-01-03'],'Net5':[1.,3.]})
        self.assertEqual(block_ci(x,repetitions=100),block_ci(x,repetitions=100))


class V2PriceSeriesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config=load_config(); cls.sessions=Sessions()
        # Deterministic exchange-session data: clean CI needs no network or
        # ignored 5-year cache. Real vendor integration is a separate command.
        dates=cls.sessions.between('2014-10-27','2026-11-25'); x=np.arange(len(dates))
        def sample(phase):
            close=80*np.exp(x*.00025+.035*np.sin(x/13+phase)+.015*np.cos(x/4))
            opening=close*(1+.003*np.sin(x/3)); adjustment=np.where(x<1800,.97,1.)
            frame=pd.DataFrame({'Open':opening,'High':np.maximum(opening,close)*1.012,
                'Low':np.minimum(opening,close)*.988,'Close':close,'Adj Close':close*adjustment,
                'Volume':(1500000+100000*np.sin(x/7)).astype(int),'Stock Splits':0.},index=dates)
            frame.loc[dates[1900],'Stock Splits']=2.
            return frame
        a=sample(0); s=sample(1)
        cls.raw=a; cls.spy_raw=s; cls.stock=Series('AAPL',a,cls.sessions,cls.config)
        cls.spy=Series('SPY',s,cls.sessions,cls.config)

    def test_features_equal_independently_seeded_prefix(self):
        f=Features(self.stock,self.spy,self.config)
        for t in [700,1300,2100,len(self.raw)-1]:
            frame=self.stock.window(t); scale=f.scale[t]
            for array,col in [(f.ema,'EMA'),(f.atr,'ATR'),(f.fast,'SMAFast'),(f.slow,'SMASlow')]:
                self.assertAlmostEqual(float(array[t]*scale),float(frame[col].iloc[-1]),places=8)
            self.assertAlmostEqual(float(f.rsi[t]),float(frame.RSI.iloc[-1]),places=7)
            close=frame.Close; m=close.ewm(span=12,adjust=False).mean()-close.ewm(span=26,adjust=False).mean()
            signal=m.ewm(span=9,adjust=False).mean()
            self.assertAlmostEqual(float(f.macd[t]*scale),float(m.iloc[-1]),places=8)
            self.assertAlmostEqual(float(f.macd_signal[t]*scale),float(signal.iloc[-1]),places=8)

    def test_future_suffix_cannot_change_detection(self):
        f=Features(self.stock,self.spy,self.config); t=2400
        prefix=Series('AAPL',self.raw.iloc[:t+1],self.sessions,self.config)
        spy=Series('SPY',self.spy_raw.loc[:prefix.dates[-1]],self.sessions,self.config)
        g=Features(prefix,spy,self.config); d1=Detector('AAPL',self.config); d2=Detector('AAPL',self.config)
        hits1=[]; hits2=[]
        for j in np.flatnonzero(g.q):
            hits1.extend(d1.step(f,int(j))); hits2.extend(d2.step(g,int(j)))
        self.assertEqual([r['EventID'] for r in hits1],[r['EventID'] for r in hits2])
        for a,b in zip(hits1,hits2):
            self.assertAlmostEqual(a['Price'],b['Price'],places=7)
            self.assertAlmostEqual(a['DepthATR'] or 0,b['DepthATR'] or 0,places=7)

    def test_execution_matches_original_reference_on_holidays(self):
        result=returns(self.stock,self.spy,[1,3,5,10],10)
        for date in ['2021-11-24','2022-07-01','2024-03-28','2026-11-25']:
            t=self.stock.dates.get_loc(date)
            for h in [1,3,5,10]:
                expected=outcome(dict(Ticker='AAPL',MarketDate=date),self.stock,self.spy,self.sessions,'2026-11-25',h,10)
                self.assertEqual(result[f'Status{h}'][t],expected['Status'])
                if expected['Status']=='complete':
                    for key,old in [('Net','NetReturnPct'),('Excess','ExcessReturnPct'),('MFE','MFEPercent'),('MAE','MAEPercent')]:
                        self.assertAlmostEqual(result[f'{key}{h}'][t],expected[old],places=9)

    def test_missing_session_is_not_compressed_and_halt_is_separate(self):
        source=self.raw.drop(pd.Timestamp('2024-04-01'))
        stock=Series('AAPL',source,self.sessions,self.config)
        result=returns(stock,self.spy,[1,5],10); t=stock.dates.get_loc('2024-03-28')
        self.assertEqual(result['Status1'][t],'missing_prices'); self.assertTrue(np.isnan(result['Net1'][t]))
        source=self.raw.copy(); source.loc['2024-04-01','Volume']=0
        stock=Series('AAPL',source,self.sessions,self.config); result=returns(stock,self.spy,[1],10)
        self.assertEqual(result['Status1'][stock.dates.get_loc('2024-03-28')],'not_tradable')


class V2StorageTests(unittest.TestCase):
    def test_review_append_idempotency_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal=Reviews(Path(tmp)/'subjective.sqlite')
            journal.add('replay:c:2026-11-25','AAPL','◎','<script>not executable</script>','request-001')
            journal.add('replay:c:2026-11-25','AAPL','◎','<script>not executable</script>','request-001')
            journal.add('replay:c:2026-11-25','AAPL','','','request-002')
            self.assertEqual(len(Reviews(journal.path).list()),2)
            self.assertEqual(journal.list()[-1]['rating'],'')
            with self.assertRaises(ValueError): journal.add('s','A','BUY','','request-003')
            with self.assertRaises(ValueError): journal.add('s','A','○','changed','request-001')
            self.assertFalse(any(k.startswith('Net') for r in journal.list() for k in r))

    def test_snapshot_immutable_and_cohort_separation(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample={'market_date':'2026-12-02','mode':'live_trial','config_hash':'c','code_hash':'d',
                    'healthy':True,'full_universe':True,'generated_at_utc':'2026-12-03T02:00:00+00:00',
                    'session_close_utc':'2026-12-02T21:00:00+00:00','next_entry_open_utc':'2026-12-03T14:30:00+00:00'}
            cohort={'config_hash':'c','code_hash':'d','frozen_at_utc':'2026-12-02T08:00:00+00:00'}
            path=immutable_snapshot(tmp,sample); digest=path.read_bytes()
            self.assertEqual(path,immutable_snapshot(tmp,sample)); self.assertEqual(path.read_bytes(),digest)
            self.assertTrue(forward_eligibility(sample,cohort))
            for patch in [{'mode':'historical_replay'},{'healthy':False},{'config_hash':'other'},
                          {'session_close_utc':'2026-12-01T21:00:00+00:00'},{'full_universe':False},
                          {'generated_at_utc':'2026-12-03T14:31:00+00:00'}]:
                self.assertFalse(forward_eligibility({**sample,**patch},cohort))


if __name__=='__main__': unittest.main()
