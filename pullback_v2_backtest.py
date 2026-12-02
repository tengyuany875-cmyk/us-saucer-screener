"""Frozen-source, local-only V2 experiment. Run pilot before the full universe."""
from __future__ import annotations
import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import time
import numpy as np
import pandas as pd

from pullback_backtest_engine import Series
from pullback_data import Sessions
from pullback_v2.core import ROOT, Features, Detector, load_config, config_hash, select
from pullback_v2.evaluation import returns, stats, block_ci, match_controls

BASE=ROOT/'output/pullback/backtest/20261126T132526580560Z-full'
CACHE=ROOT/'cache/backtest/2014-10-27_2026-11-25'


def hashes():
    names=subprocess.check_output(['git','ls-files','-z'],cwd=ROOT).decode().split('\0')
    return {n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in names if n}


def raw(ticker, expected=None):
    path=CACHE/f'{ticker}.csv.gz'; meta=json.loads((CACHE/f'{ticker}.json').read_text())
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    if digest!=meta['sha256'] or (expected and digest!=expected): raise ValueError(f'{ticker}: source hash mismatch')
    return pd.read_csv(path,index_col='Date',parse_dates=True),digest


def initialize(config,spy_raw,expected):
    global CONFIG,SPY,SESSIONS,EXPECTED
    CONFIG=config; SESSIONS=Sessions(); SPY=Series('SPY',spy_raw,SESSIONS,config); EXPECTED=expected


def worker(ticker):
    try:
        data,digest=raw(ticker,EXPECTED.get(ticker))
        stock=Series(ticker,data,SESSIONS,CONFIG); f=Features(stock,SPY,CONFIG)
        evaluation=CONFIG['evaluation']; detector=Detector(ticker,CONFIG)
        future=returns(stock,SPY,evaluation['horizons'],evaluation['cost_bps_per_side'])
        signals=[]; hit=np.zeros(len(data),bool)
        # Start before the evaluation interval so event identity is not reset at
        # split boundaries. No outcomes are supplied to Features or Detector.
        for t in np.flatnonzero(f.q):
            rows=detector.step(f,int(t))
            if not evaluation['start']<=str(f.dates[t].date())<=evaluation['end']: continue
            for row in rows:
                row.update({k:v[t].item() if hasattr(v[t],'item') else v[t] for k,v in future.items()})
                signals.append(row); hit[t]=True
        mask=f.common & f.spy_q & (f.dates>=evaluation['start']) & (f.dates<=evaluation['end'])
        indexes=np.flatnonzero(mask)
        pool=pd.DataFrame(dict(Ticker=ticker,MarketDate=f.dates[indexes].strftime('%Y-%m-%d'),ADV20=f.adv[indexes],
                               ATRPct=f.atr[indexes]/f.c[indexes]*100,RS63=f.rs[63][indexes],
                               Slope20=f.slope[indexes],Candidate=hit[indexes],
                               **{k:v[indexes] for k,v in future.items()}))
        transitions=[r for r in detector.transitions if evaluation['start']<=r['MarketDate']<=evaluation['end']]
        dates=f.dates.strftime('%Y-%m-%d')
        coverage=[dict(MarketDate=dates[t],Quality=bool(f.q[t]),Present=True) for t in np.flatnonzero((f.dates>=evaluation['start'])&(f.dates<=evaluation['end']))]
        # Aggregate counts rather than returning millions of Python dictionaries.
        coverage=pd.DataFrame(coverage)
        return signals,pool,transitions,dict(Ticker=ticker,Status='available',SHA256=digest,Rows=len(data),
                    LastBar=dates[-1],LatestQuality=bool(f.q[-1])),coverage
    except (OSError,ValueError,KeyError,IndexError) as exc:
        return [],pd.DataFrame(),[],dict(Ticker=ticker,Status='unavailable',Error=f'{type(exc).__name__}: {exc}'),pd.DataFrame()


def regime(spy,config):
    c=spy.close; sma=spy.full.SMAFast.to_numpy(); old=np.maximum(np.arange(len(c))-20,0)
    # Prespecified descriptive buckets, never gates or optimized thresholds.
    slope=sma/sma[old]-1
    values=np.where((c>sma)&(slope>.01),'up',np.where((c<sma)&(slope<-.01),'down','sideways'))
    return pd.DataFrame(dict(MarketDate=spy.dates.strftime('%Y-%m-%d'),Regime=values,SPYClose=c,SPYSMA50=sma))


def save_json(path,value):
    def clean(x):
        if isinstance(x,dict): return {str(k):clean(v) for k,v in x.items()}
        if isinstance(x,(list,tuple)): return [clean(v) for v in x]
        if isinstance(x,(np.integer,np.bool_)): return x.item()
        if isinstance(x,(float,np.floating)): return float(x) if np.isfinite(x) else None
        return x
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(clean(value),ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def summarize(signals,pool,calendar,config,out):
    records=[]; daily=[]; limit=config['common']['maximum_selected']; bydate=dict(tuple(signals.groupby('MarketDate')))
    previous=None
    for date in calendar:
        group=bydate.get(date,pd.DataFrame())
        ranked=select(group.to_dict('records'),limit) if len(group) else []
        current={r['Ticker'] for r in ranked if r['Selected']}
        for row in ranked:
            records.append({k:v for k,v in row.items() if k not in ['TypeDetails','Types','Events']})
        daily.append(dict(MarketDate=date,Candidates=len(ranked),Selected=len(current),Under20=len(current)<20,
                          Entries=len(current-previous) if previous is not None else None,
                          ReplacementPct=len(current-previous)/len(current)*100 if previous is not None and current else None,
                          JaccardTurnoverPct=(1-len(current&previous)/len(current|previous))*100 if previous is not None and current|previous else None))
        previous=current
    ranked=pd.DataFrame(records); frequency=pd.DataFrame(daily)
    frequency.to_csv(out/'daily_frequency.csv',index=False)
    selection=ranked[['MarketDate','Ticker','Rank','Selected']]
    signals=signals.merge(selection,on=['MarketDate','Ticker'],how='left',validate='many_to_one')
    signals=signals.merge(regime(SPY,config)[['MarketDate','Regime']],on='MarketDate',validate='many_to_one')
    signals['Year']=signals.MarketDate.str[:4]
    signals['Period']=np.where(signals.MarketDate<'2024-01-01','development',np.where(signals.MarketDate<'2025-01-01','validation_2024','previously_seen_2025_26'))
    # Mark the last 10 sessions before each split boundary; do not present labels
    # crossing into the next split as within-period evidence.
    boundary=set()
    for end in ['2023-12-29','2024-12-31']:
        boundary.update([d for d in calendar if d<=end][-10:])
    signals['BoundaryPurged']=signals.MarketDate.isin(boundary)
    # First observation of each independent type episode; no daily water-filling.
    first=signals.sort_values(['MarketDate','Ticker','Type']).drop_duplicates('EventID',keep='first')
    selected_first=signals.loc[signals.Selected].sort_values(['MarketDate','Ticker','Type']).drop_duplicates('EventID')
    metrics=[]
    def add(label,frame,field='',value=''):
        for h in config['evaluation']['horizons']:
            metrics.append(dict(Cohort=label,Group=field,Value=value,Horizon=h,**stats(frame,h)))
    add('all_first_events',first)
    add('first_selected_events',selected_first)
    for type_,part in first.groupby('Type'): add('type',part,'Type',type_)
    for stage,part in first.groupby('Stage'): add('stage',part,'Stage',stage)
    for group in ['Regime','Year','Period']:
        for key,part in first.groupby(group): add('first_event_'+group,part.loc[~part.BoundaryPurged] if group=='Period' else part,group,key)
    # Rank comparison at first eligibility, not retrospectively first winning
    # appearance. The daily view is also saved, explicitly dependent observations.
    for label,frame in [('first_event',first),('daily_ticker',ranked)]:
        for name,mask in [('top20',frame.Rank<=20),('outside20',frame.Rank>20),('top5',frame.Rank<=5),('top10',frame.Rank<=10)]:
            add(label+'_'+name,frame.loc[mask])
    for type_,part in first.groupby('Type'):
        for name,mask in [('top20',part.Rank<=20),('outside20',part.Rank>20)]: add('type_rank',part.loc[mask],type_,name)
    # Trend benchmarks are weighted equally within each day and then across days.
    benchmark=[]
    ordered=pool.sort_values(['MarketDate','RS63','ADV20','Ticker'],ascending=[True,False,False,True],na_position='last')
    rs20=ordered.groupby('MarketDate',sort=False).head(20)
    for label,frame in [('all_common_trend',pool),('simple_rs_top20',rs20),('v2_top20',ranked.loc[ranked.Selected]),('v2_outside20',ranked.loc[~ranked.Selected])]:
        for h in config['evaluation']['horizons']:
            day=frame.groupby('MarketDate')[[f'Net{h}',f'Excess{h}',f'MFE{h}',f'MAE{h}']].mean().reset_index()
            benchmark.append(dict(Cohort=label,Horizon=h,**stats(day,h)))
    pd.DataFrame(benchmark).to_csv(out/'daily_equal_weight_benchmarks.csv',index=False)
    # Matching is intentionally performed only after candidates/ranks are fixed.
    matched=match_controls(first,pool,config)
    matched.to_csv(out/'matched_controls.csv.gz',index=False)
    match_summary=[]
    for type_,part in matched.groupby('Type'):
        for h in config['evaluation']['horizons']:
            valid=part.loc[part[f'Difference{h}'].notna()]
            match_summary.append(dict(Type=type_,Horizon=h,Events=len(part),Matched=int(part.Matched.sum()),Complete=len(valid),
                                      CoveragePct=float(part.Matched.mean()*100),MeanDifference=float(valid[f'Difference{h}'].mean())))
    pd.DataFrame(match_summary).to_csv(out/'matching_summary.csv',index=False)
    intervals={}
    for label,frame in [('all',first),('top20',first.loc[first.Rank<=20]),('outside20',first.loc[first.Rank>20])]+[(k,v) for k,v in first.groupby('Type')]:
        intervals[label]=dict(MeanNet5=block_ci(frame,repetitions=config['evaluation']['bootstrap_repetitions'],calendar=calendar),
                              MeanExcess5=block_ci(frame,value='Excess5',repetitions=config['evaluation']['bootstrap_repetitions'],calendar=calendar))
    # Paired daily top20-minus-outside difference retains market-day pairing.
    means=ranked.assign(Cohort=np.where(ranked.Selected,'top20','outside20')).groupby(['MarketDate','Cohort']).Net5.mean().unstack().reindex(columns=['top20','outside20'])
    paired=(means.top20-means.outside20).rename('Net5').reset_index()
    intervals['paired_daily_top_minus_outside']=dict(Mean=float(paired.Net5.mean()),CI=block_ci(paired,repetitions=config['evaluation']['bootstrap_repetitions'],calendar=calendar))
    pd.DataFrame(metrics).to_csv(out/'metrics.csv',index=False)
    signals.to_csv(out/'observations.csv.gz',index=False)
    first.to_csv(out/'first_events.csv.gz',index=False)
    selected_first.to_csv(out/'first_selected_events.csv.gz',index=False)
    ranked.to_csv(out/'daily_ranks.csv.gz',index=False)
    save_json(out/'confidence_intervals.json',intervals)
    summary=dict(Sessions=len(calendar),MeanCandidates=float(frequency.Candidates.mean()),MedianCandidates=float(frequency.Candidates.median()),
                 MeanSelected=float(frequency.Selected.mean()),Under20Days=int(frequency.Under20.sum()),Under20Pct=float(frequency.Under20.mean()*100),
                 MeanReplacementPct=float(frequency.ReplacementPct.mean()),MeanJaccardTurnoverPct=float(frequency.JaccardTurnoverPct.mean()),
                 TypeEvents=first.Type.value_counts().to_dict(),UniqueTickerEvents=len(first),
                 FirstEventPerformance5=stats(first),Top20FirstEvent5=stats(first.loc[first.Rank<=20]),Outside20FirstEvent5=stats(first.loc[first.Rank>20]))
    save_json(out/'summary.json',summary)
    return summary


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--pilot',action='store_true'); parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--output'); args=parser.parse_args()
    start=time.perf_counter(); config=load_config()
    out=ROOT/(args.output or ('output/pullback_v2/backtest/pilot' if args.pilot else 'output/pullback_v2/backtest/verified')); out.mkdir(parents=True,exist_ok=True)
    if (out/'summary.json').exists(): raise SystemExit('Output already completed. Choose a new output directory to preserve the run.')
    baseline=hashes(); sourcehash=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    universe=pd.read_csv(BASE/'universe.csv'); tickers=universe.Ticker.tolist()
    if args.pilot: tickers=[t for t in ['AAPL','MSFT','NVDA','META','AMZN','AMD','JPM','XOM','UNH','CAT','AVGO','PLTR'] if t in tickers]
    expected=pd.read_csv(BASE/'data_status.csv').set_index('Ticker').sha256.dropna().to_dict()
    spy_raw,spy_sha=raw('SPY'); initialize(config,spy_raw,expected)
    calendar=SESSIONS.between(config['evaluation']['start'],config['evaluation']['end']).strftime('%Y-%m-%d').tolist()
    save_json(out/'protocol.json',dict(Config=config,ConfigHash=config_hash(config),BaselineHashes=baseline,
               StartedUTC=pd.Timestamp.now(tz='UTC').isoformat(),ScriptSHA256=sourcehash,SPYSHA256=spy_sha,Pilot=args.pilot,
               UniverseCount=len(tickers),Source='frozen 2026-11-25 Yahoo vintage; current-survivor universe',
               NoCleanHistoricalHoldout=True,ForwardStarted=False))
    universe.loc[universe.Ticker.isin(tickers)].to_csv(out/'universe.csv',index=False)
    allsignals=[]; pools=[]; transitions=[]; statuses=[]; coverage=[]
    with ProcessPoolExecutor(max_workers=args.workers,initializer=initialize,initargs=(config,spy_raw,expected)) as executor:
        for count,(signals,pool,changes,status,cov) in enumerate(executor.map(worker,tickers,chunksize=8),1):
            allsignals.extend(signals); transitions.extend(changes); statuses.append(status)
            if len(pool): pools.append(pool)
            if len(cov): coverage.append(cov)
            if count%200==0 or count==len(tickers): print(f'{count}/{len(tickers)} tickers; {len(allsignals)} type observations; {time.perf_counter()-start:.1f}s',flush=True)
    pd.DataFrame(statuses).to_csv(out/'source_status.csv',index=False)
    pd.DataFrame(transitions).to_csv(out/'transitions.csv.gz',index=False)
    pd.concat(coverage).groupby('MarketDate')[['Quality','Present']].sum().reindex(calendar,fill_value=0).assign(Universe=len(tickers)).to_csv(out/'daily_coverage.csv')
    pool=pd.concat(pools,ignore_index=True); pool.to_csv(out/'common_pool.csv.gz',index=False)
    signals=pd.DataFrame(allsignals)
    signals.to_csv(out/'raw_observations.csv.gz',index=False)
    regime(SPY,config).to_csv(out/'market.csv',index=False)
    print('Detection frozen; summarizing frequency, rank cohorts and matched controls',flush=True)
    summary=summarize(signals,pool,calendar,config,out)
    elapsed=time.perf_counter()-start
    save_json(out/'verification.json',dict(Seconds=elapsed,TrackedFilesUnchanged=baseline==hashes(),
               SourceFiles=len(statuses),Available=sum(s['Status']=='available' for s in statuses),
               AllSelectedAtMost20=summary['MeanSelected']<=20,
               ConfigHashUnchanged=config_hash(load_config())==config_hash(config)))
    print(json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
    print(f'Finished: {out}; {elapsed:.1f}s',flush=True)


if __name__=='__main__': main()
