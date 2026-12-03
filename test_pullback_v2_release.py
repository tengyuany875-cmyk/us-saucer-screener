from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import pandas as pd
import numpy as np

from pullback_data import Sessions
from pullback_v2.core import load_config,config_hash
from pullback_v2.artifacts import code_hash
from pullback_v2.live_data import IncrementalData, merge_window
from pullback_v2.publishing import update, publish_snapshot
from pullback_v2.market_cap_view import select_groups


def prices(dates):
    x=np.arange(len(dates)); close=100+x*.01
    return pd.DataFrame(dict(Open=close,High=close+1,Low=close-1,Close=close,
        **{'Adj Close':close,'Stock Splits':np.zeros(len(x))},Volume=np.full(len(x),1000000)),index=dates).rename_axis('Date')


class V2AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.config=load_config(); self.sessions=Sessions()
        self.days=self.sessions.between('2024-11-01','2026-12-02')
        self.frame=prices(self.days)

    def test_delta_equals_full_window_and_dividend_rebases_old_history(self):
        old=self.frame.iloc[:-1]; new=self.frame.iloc[-8:].copy(); new['Adj Close']*=.99
        combined=merge_window(old,new,'2024-11-01')
        expected=self.frame.copy(); expected['Adj Close']*=.99
        pd.testing.assert_frame_equal(combined,expected)

    def test_splits_inconsistent_adjustments_gaps_and_revisions_require_full(self):
        old=self.frame.iloc[:-1]
        for change in ['split','revision','factor','no_overlap']:
            new=self.frame.iloc[-8:].copy()
            if change=='split': new.loc[new.index[-1],'Stock Splits']=2
            if change=='revision': new.iloc[0,new.columns.get_loc('Close')]+=1
            if change=='factor': new.iloc[0,new.columns.get_loc('Adj Close')]*=.99
            if change=='no_overlap': new=new.iloc[-1:]
            with self.assertRaises(ValueError): merge_window(old,new,'2024-11-01')

    def seed(self,root,frame=None):
        source=self.frame.iloc[:-1] if frame is None else frame
        path=root/'AAPL.csv'; source.to_csv(path)
        (root/'AAPL.json').write_text(json.dumps(dict(schema=1,as_of=str(source.index[-1].date()),
            history_calendar_days=760,sha256=hashlib.sha256(path.read_bytes()).hexdigest())),encoding='utf-8')

    def test_seed_read_only_delta_request_and_exact_day_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); seed=root/'v1'; seed.mkdir(); self.seed(seed); before=(seed/'AAPL.csv').read_bytes(); calls=[]
            def provider(**args):
                calls.append(args); return self.frame.loc[args['start']:]
            data=IncrementalData(root/'v2',self.config,self.sessions,'2026-12-02',downloader=provider,seed_roots=[seed])
            data.config['data']['pause_seconds']=0
            quote=list(data.fetch(['AAPL']))[0]; self.assertEqual(quote.status,'ok'); self.assertEqual(data.stats['incremental'],1)
            self.assertGreater(calls[0]['start'],'2026-11-01'); self.assertEqual((seed/'AAPL.csv').read_bytes(),before)
            self.assertEqual(list(data.fetch(['AAPL']))[0].source,'cache'); self.assertEqual(len(calls),1)

    def test_split_fallback_and_failed_delta_do_not_adopt_stale_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.seed(root); calls=[]
            revised=self.frame.copy(); revised.loc[revised.index[-1],'Stock Splits']=2
            def provider(**args): calls.append(args); return revised.loc[args['start']:]
            data=IncrementalData(root,self.config,self.sessions,'2026-12-02',downloader=provider)
            data.config['data']['pause_seconds']=0
            self.assertEqual(list(data.fetch(['AAPL']))[0].status,'ok'); self.assertEqual(data.stats['full_fallback'],1); self.assertEqual(len(calls),2)
            data=IncrementalData(root,self.config,self.sessions,'2026-12-03',downloader=lambda **kw:pd.DataFrame())
            data.config['data'].update(attempts=1,pause_seconds=0)
            self.assertFalse(list(data.fetch(['AAPL']))[0].price_success)

    def test_circuit_breaker_stops_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            def provider(**kw): calls.append(kw); return pd.DataFrame()
            data=IncrementalData(tmp,self.config,self.sessions,'2026-12-02',downloader=provider)
            data.config['data'].update(batch_size=1,max_failed_batches=2,attempts=1,pause_seconds=0)
            result=list(data.fetch(['AAPL','MSFT','AMZN']))
            self.assertEqual(len(calls),2); self.assertEqual(result[-1].status,'not_attempted')

    def test_monthly_refresh_and_corrupt_seed_are_not_spliced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); self.seed(root)
            meta_path=root/'AAPL.json'; meta=json.loads(meta_path.read_text()); meta['last_full_as_of']='2026-10-01'; meta_path.write_text(json.dumps(meta))
            data=IncrementalData(root,self.config,self.sessions,'2026-12-02',downloader=lambda **kw:pd.DataFrame())
            self.assertIsNone(data.seed('AAPL'))
            meta.pop('last_full_as_of'); meta_path.write_text(json.dumps(meta)); (root/'AAPL.csv').write_text('corrupt')
            self.assertIsNone(data.seed('AAPL'))


class V2PublishingTests(unittest.TestCase):
    def setUp(self):
        self.work=tempfile.TemporaryDirectory(); self.addCleanup(self.work.cleanup)
        patcher=patch('pullback_v2.publishing.WORK',Path(self.work.name)); patcher.start(); self.addCleanup(patcher.stop)

    def snapshot(self,day='2026-12-02',healthy=True):
        _,view=select_groups([],{'entries':{}})
        return dict(schema=1,mode='live_trial',market_date=day,healthy=healthy,full_universe=True,
            candidates=0,selected=[],display_selection=view,universe_count=100,price_present_count=100,quality_count=95,price_present_rate=1.,quality_rate=.95,seconds=2,
            config_hash=config_hash(load_config()),code_hash=code_hash())

    def test_failure_keeps_prior_results_and_reports_stale_expected_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); publish_snapshot(self.snapshot('2026-12-01'),root,{'status':'updated'})
            before=(root/'index.json').read_bytes()
            result=update(load_config(),root,scanner=lambda c:self.snapshot(healthy=False),
                now=datetime(2026,12,3,2,tzinfo=timezone.utc),refresh_metadata=False)
            self.assertEqual(result['status'],'failed'); self.assertEqual((root/'index.json').read_bytes(),before)
            self.assertEqual(json.loads((root/'status.json').read_text())['expected_market_date'],'2026-12-02')

    def test_healthy_zero_candidates_is_valid_no_historical_replay_adopted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); result=update(load_config(),root,scanner=lambda c:self.snapshot(),
                now=datetime(2026,12,3,2,tzinfo=timezone.utc),refresh_metadata=False)
            self.assertEqual(result['status'],'updated'); index=json.loads((root/'index.json').read_text())
            self.assertEqual(index['snapshots'][0]['count'],0)
            for patch in [{'healthy':False},{'full_universe':False},{'mode':'historical_replay'},
                          {'price_present_count':94},{'price_present_rate':.5}]:
                with self.assertRaises(ValueError): publish_snapshot({**self.snapshot(),**patch},root,{})
            self.assertTrue((root/'reviews.js').exists()); self.assertNotIn('/api/',(root/'index.html').read_text())

    def test_current_day_no_network_and_retention(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for day in ['2026-11-27','2026-11-30','2026-12-01','2026-12-02']:
                publish_snapshot(self.snapshot(day),root,{},keep=2)
            self.assertEqual(len(list((root/'snapshots').glob('*.json'))),2)
            def fail(c): raise AssertionError('Network should not run')
            result=update(load_config(),root,scanner=fail,now=datetime(2026,12,3,2,tzinfo=timezone.utc),refresh_metadata=False)
            self.assertEqual(result['status'],'current')

    def test_daily_runner_without_research_outputs_preserves_published_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); root.joinpath('report.html').write_text('approved research report',encoding='utf-8')
            publish_snapshot(self.snapshot(),root,{})
            self.assertEqual(root.joinpath('report.html').read_text(encoding='utf-8'),'approved research report')


if __name__=='__main__': unittest.main()
