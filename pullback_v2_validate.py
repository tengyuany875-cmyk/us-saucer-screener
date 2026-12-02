"""Expand the pilot's independent prefix and execution checks before trial use."""
from __future__ import annotations
import argparse
import json
import time
from pathlib import Path
import numpy as np
import pandas as pd
from pullback_backtest_engine import Series, outcome
from pullback_data import Sessions
from pullback_v2.core import ROOT, Features, Detector, load_config, select, config_hash
from pullback_v2.evaluation import returns
from pullback_v2_backtest import raw, save_json


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('--run',default='output/pullback_v2/backtest/verified'); args=parser.parse_args()
    started=time.perf_counter(); config=load_config(); sessions=Sessions(); sraw,_=raw('SPY'); spy=Series('SPY',sraw,sessions,config)
    tickers=['AAPL','MSFT','NVDA','META','AMZN','AMD','JPM','XOM','UNH','CAT','AVGO','PLTR']
    prefix_checks=execution_checks=episode_checks=0
    for ticker in tickers:
        source,_=raw(ticker); stock=Series(ticker,source,sessions,config); f=Features(stock,spy,config)
        positions=np.flatnonzero(f.q & (f.dates>='2021-11-25'))
        if not len(positions): continue
        for t in positions[np.linspace(0,len(positions)-1,12).astype(int)]:
            window=stock.window(int(t)); scale=f.scale[t]
            for key,col in [('ema','EMA'),('atr','ATR'),('fast','SMAFast'),('slow','SMASlow')]:
                np.testing.assert_allclose(getattr(f,key)[t]*scale,window[col].iloc[-1],rtol=2e-10,atol=1e-8); prefix_checks+=1
            np.testing.assert_allclose(f.rsi[t],window.RSI.iloc[-1],rtol=2e-10,atol=1e-8); prefix_checks+=1
        future=returns(stock,spy,[1,3,5,10],10)
        for t in positions[np.linspace(0,len(positions)-1,8).astype(int)]:
            for h in [1,3,5,10]:
                ref=outcome(dict(MarketDate=str(f.dates[t].date())),stock,spy,sessions,'2026-11-25',h,10)
                assert future[f'Status{h}'][t]==ref['Status']; execution_checks+=1
                if ref['Status']=='complete':
                    for key,col in [('Net','NetReturnPct'),('MFE','MFEPercent'),('MAE','MAEPercent'),('Excess','ExcessReturnPct')]:
                        np.testing.assert_allclose(future[f'{key}{h}'][t],ref[col],atol=1e-10); execution_checks+=1
        # Reconstruct the whole event stream after removing every future bar.
        for cutoff in [positions[len(positions)//3],positions[len(positions)*2//3]]:
            prefix_raw=source.iloc[:cutoff+1].copy()
            # The frozen vendor CSV is split-normalized through 2026-11-25.
            # Recreate the prefix vintage in the signal date's nominal units;
            # this uniform conversion uses no future return/price observation.
            split_unit=stock.future_split[cutoff]
            prefix_raw[['Open','High','Low','Close','Adj Close']]*=split_unit
            prefix_raw['Volume']/=split_unit
            prefix=Series(ticker,prefix_raw,sessions,config)
            pspy=Series('SPY',sraw.loc[:prefix.dates[-1]],sessions,config); g=Features(prefix,pspy,config)
            a,b=Detector(ticker,config),Detector(ticker,config); hits1=[]; hits2=[]
            for t in np.flatnonzero(g.q):
                hits1.extend(a.step(f,int(t))); hits2.extend(b.step(g,int(t)))
            seq1=[(r['EventID'],r['MarketDate'],r['Stage']) for r in hits1]; seq2=[(r['EventID'],r['MarketDate'],r['Stage']) for r in hits2]
            assert seq1==seq2, (ticker,str(prefix.dates[-1]),len(seq1),len(seq2),list(set(seq1)^set(seq2))[:5])
            episode_checks+=1
    run=ROOT/args.run; observations=pd.read_csv(run/'observations.csv.gz'); daily=pd.read_csv(run/'daily_ranks.csv.gz')
    assert daily.groupby('MarketDate').Selected.sum().max()<=20
    assert not daily.duplicated(['Ticker','MarketDate']).any()
    first=pd.read_csv(run/'first_events.csv.gz'); assert not first.EventID.duplicated().any()
    assert observations.groupby(['MarketDate','Ticker']).Rank.nunique().max()==1
    transitions=pd.read_csv(run/'transitions.csv.gz')
    example=transitions.loc[transitions.From.eq('forming')&transitions.To.eq('early_rebound')]
    save_json(run/'expanded_validation.json',dict(Tickers=len(tickers),IndicatorReferenceChecks=prefix_checks,
        ExecutionReferenceChecks=execution_checks,FutureSuffixEpisodeChecks=episode_checks,Max20UniqueTickers=True,
        FirstEventsUnique=True,FormingToReboundTransitions=len(example),TransitionExamples=example.head(8).to_dict('records'),
        ConfigHash=config_hash(config),Seconds=time.perf_counter()-started))
    print(f'Passed: {prefix_checks} indicator, {execution_checks} execution, {episode_checks} future-suffix checks; {len(example)} forming-to-rebound transitions')


if __name__=='__main__': main()
