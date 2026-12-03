"""Display quotas and order must not change the baseline detection cohort."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pullback_v2.market_cap_view import select_groups, valid_cap, validate_snapshot
from pullback_v2.publishing import publish_snapshot, update
from pullback_v2.core import load_config, config_hash
from pullback_v2.artifacts import code_hash
from datetime import datetime, timezone


def selection(entries):
    ranked = [dict(Ticker=ticker, Rank=i, Selected=i<=20, Type='shallow', Events=[ticker])
              for i, ticker in enumerate(entries, 1)]
    metadata = dict(entries={ticker: dict(market_cap_usd=cap, rank=i) for i, (ticker, cap) in enumerate(entries.items(), 1)},
                    ranked_count=5000, fetched_at_utc='2026-12-02T00:00:00+00:00')
    selected, view = select_groups(ranked, metadata)
    cards = [{**row, 'market_cap_usd': row['MarketCapUSD'], 'chart': [{'date':'2026-12-02'}]} for row in selected]
    snapshot = dict(schema=1,mode='live_trial',market_date='2026-12-02',healthy=True,full_universe=True,
                    candidates=len(ranked),selected=cards,display_selection=view,universe_count=100,price_present_count=100,
                    quality_count=100,price_present_rate=1.,quality_rate=1.,seconds=1,
                    config_hash=config_hash(load_config()),code_hash=code_hash())
    return ranked, metadata, snapshot


class MarketCapViewTests(unittest.TestCase):
    def test_exact_dollar_boundaries_and_raw_numeric_order(self):
        _, _, snapshot = selection({'SMALL':1999999999, 'MID':2000000000, 'LARGE':10000000000,
                                     'MIDTOP':9999999999, 'BIG':10000000001})
        validate_snapshot(snapshot)
        self.assertEqual([(c['Ticker'],c['CapGroup'],c['CapRank']) for c in snapshot['selected']],
                         [('BIG','large',1),('LARGE','large',2),('MIDTOP','mid',1),('MID','mid',2),('SMALL','small',1)])

    def test_each_group_uses_the_entire_pool_with_independent_twenty_limits(self):
        entries={**{f'L{i:02}':1e10+i for i in range(25)},**{f'M{i:02}':2e9+i for i in range(25)},
                 **{f'S{i:02}':1e9+i for i in range(25)}}
        ranked, _, snap = selection(entries)
        validate_snapshot(snap)
        self.assertEqual(len(snap['selected']),60)
        self.assertEqual([c['Ticker'] for c in snap['selected'][:2]],['L24','L23'])
        self.assertEqual(snap['selected'][20]['Ticker'],'M24')
        self.assertEqual(snap['selected'][40]['Ticker'],'S24')
        self.assertEqual(sum(row['Selected'] for row in ranked),20)
        self.assertFalse(snap['selected'][20]['Selected'])
        self.assertEqual(snap['display_selection']['groups']['mid'],{'eligible':25,'selected':20})

    def test_ties_use_ticker_and_unrounded_caps_decide_order(self):
        _, _, snap=selection({'ZZZ':'10000000000.02','BBB':'10000000000.01','AAA':'10000000000.01'})
        self.assertEqual([r['Ticker'] for r in snap['selected']],['ZZZ','AAA','BBB'])

    def test_fewer_candidates_are_not_padded_and_unknown_values_are_not_small(self):
        _, _, snap=selection({'BIG':1e11,'SMALL':1e9,'MISSING':None,'ZERO':0,'INVALID':'NaN','INF':float('inf'),'BOOL':True})
        validate_snapshot(snap)
        self.assertEqual([r['Ticker'] for r in snap['selected']],['BIG','SMALL'])
        self.assertEqual(snap['display_selection']['unknown_count'],5)
        self.assertEqual(snap['display_selection']['groups']['mid'],{'eligible':0,'selected':0})
        for value in [None,True,False,0,-1,'Infinity','invalid',float('nan')]: self.assertIsNone(valid_cap(value))

    def test_baseline_rows_rank_flags_and_full_us_reference_are_unchanged(self):
        ranked, metadata, snap=selection({'SMALL':1e9,'BIG':1e12})
        before=deepcopy(ranked); metadata_before=deepcopy(metadata)
        select_groups(ranked,metadata)
        self.assertEqual(ranked,before); self.assertEqual(metadata,metadata_before)
        self.assertEqual(snap['selected'][0]['Rank'],2)
        self.assertEqual(metadata['ranked_count'],5000)

    def test_duplicate_candidates_are_not_silently_counted_twice(self):
        ranked, metadata, _=selection({'BIG':1e12})
        with self.assertRaises(ValueError): select_groups(ranked+ranked,metadata)

    def test_card_keeps_full_us_reference_rank_separate_from_group_rank(self):
        from pullback_v2.artifacts import card
        row={'Ticker':'AAA','CapGroup':'mid','CapRank':1,'Rank':50}
        metadata={'entries':{'AAA':{'market_cap_usd':'2500000000','rank':850}},'ranked_count':5000}
        with patch('pullback_v2.artifacts.chart',return_value=[]):
            rendered=card(row,None,'2026-12-02',load_config(),metadata)
        self.assertEqual(rendered['market_cap_usd'],2500000000)
        self.assertEqual(rendered['market_rank'],'参考850位')
        self.assertEqual(rendered['market_reference_count'],5000)
        self.assertEqual(rendered['CapRank'],1)
        self.assertEqual(rendered['Rank'],50)

    def test_invalid_group_rank_order_and_counts_are_rejected(self):
        _, _, original=selection({'BIG':1e12,'LESS':1e11,'MID':3e9})
        for kind in ['group','rank','order','duplicate','count','policy']:
            snap=deepcopy(original)
            if kind=='group': snap['selected'][0]['CapGroup']='small'
            if kind=='rank': snap['selected'][0]['CapRank']=20
            if kind=='order': snap['selected'][0],snap['selected'][1]=snap['selected'][1],snap['selected'][0]
            if kind=='duplicate': snap['selected'][1]['Ticker']='BIG'
            if kind=='count': snap['display_selection']['groups']['mid']['eligible']=99
            if kind=='policy': snap['display_selection']['rules']['maximum_per_group']=21
            with self.subTest(kind=kind),self.assertRaises(ValueError): validate_snapshot(snap)

    def test_legacy_twenty_and_real_zero_remain_valid_but_all_missing_caps_do_not(self):
        _, _, zero=selection({}); validate_snapshot(zero)
        validate_snapshot({'selected':[]})
        _, _, missing=selection({'MISSING':None})
        with self.assertRaises(ValueError): validate_snapshot(missing)
        with self.assertRaises(ValueError): validate_snapshot({'selected':[{'Ticker':str(i)} for i in range(21)]})

    def test_publisher_accepts_sixty_and_metadata_failure_preserves_previous_day(self):
        _, _, sixty=selection({**{f'L{i:02}':1e11+i for i in range(20)},**{f'M{i:02}':3e9+i for i in range(20)},
                               **{f'S{i:02}':1e9+i for i in range(20)}})
        _, _, missing=selection({'UNKNOWN':None})
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); work=root/'work'; destination=root/'public'
            with patch('pullback_v2.publishing.WORK',work):
                publish_snapshot(sixty,destination,{'status':'updated'})
                path=destination/'snapshots/live-2026-12-02.json'; before=path.read_bytes()
                missing['code_hash']='changed-to-force-scan'
                status=update(load_config(),destination,force=True,scanner=lambda config:missing,
                              now=datetime(2026,12,3,2,tzinfo=timezone.utc),refresh_metadata=False)
                self.assertEqual(status['status'],'failed')
                self.assertEqual(path.read_bytes(),before)
                saved=json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(len(saved['selected']),60)

    def test_old_current_day_view_is_rebuilt_instead_of_silently_skipped(self):
        _, _, snapshot=selection({}); legacy={k:v for k,v in snapshot.items() if k!='display_selection'}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch('pullback_v2.publishing.WORK',root/'work'):
                publish_snapshot(legacy,root/'public',{})
                calls=[]
                def scan(config): calls.append(True); return snapshot
                status=update(load_config(),root/'public',scanner=scan,
                              now=datetime(2026,12,3,2,tzinfo=timezone.utc),refresh_metadata=False)
                self.assertEqual(status['status'],'updated')
                self.assertEqual(len(calls),1)


if __name__=='__main__': unittest.main()
