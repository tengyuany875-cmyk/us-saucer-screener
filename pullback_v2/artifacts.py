"""UI-safe, date-truncated chart payloads, independent from objective labels."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from pullback_backtest_engine import Series
from pullback_data import Sessions
from pullback_v2.core import ROOT, Features, Detector, config_hash, select
from market_caps import format_market_cap, format_market_rank
from pullback_v2.market_cap_view import valid_cap, select_groups, validate_snapshot


def code_hash():
    paths=[ROOT/'pullback_v2/core.py',ROOT/'pullback_v2_config.json',ROOT/'pullback_backtest_engine.py',ROOT/'pullback_screener.py']
    return hashlib.sha256(b''.join(p.read_bytes() for p in paths)).hexdigest()


def clean(value):
    if isinstance(value,dict): return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)): return [clean(v) for v in value]
    if isinstance(value,(np.bool_,np.integer)): return value.item()
    if isinstance(value,(np.floating,float)): return float(value) if np.isfinite(value) else None
    return value


def write(path,value):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp'); temp.write_text(json.dumps(clean(value),ensure_ascii=False,allow_nan=False),encoding='utf-8'); temp.replace(path)


def reference():
    path=ROOT/'output/pullback_v2/reference/current_metadata.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(entries={},ranked_count=0,fetched_at_utc='')


def chart(stock,day,config,bars=90):
    t=stock.dates.get_loc(day); frame=stock.window(t).tail(bars)
    # Each snapshot uses only prices at/before its decision day, including when
    # the source file also contains later evaluation outcomes.
    result=[]
    for date,row in frame.iterrows():
        result.append(dict(date=str(date.date()),open=float(row.Open),high=float(row.High),low=float(row.Low),
                           close=float(row.Close),volume=float(row.Volume),ema=float(row.EMA),sma=float(row.SMAFast)))
    return clean(result)


def card(row,stock,day,config,metadata,earnings=None):
    allowed=['Ticker','Type','Types','Events','EventID','AnchorDate','Stage','Age','DepthATR','Price','RS63','RS20','ADV20',
             'RSI','ATRPct','MACDHistogram','SupportRecovered','SupportDistanceATR','Support','AnchorLevel','AnchorATR',
             'StopReference','TargetReference','DrawdownPct','RR','Rank','CapGroup','CapRank']
    result={k:row.get(k) for k in allowed}
    entry=metadata['entries'].get(row['Ticker'],{})
    result.update(name=entry.get('name',row['Ticker']),sector=entry.get('sector','不明'),
                  market_cap=format_market_cap(entry.get('market_cap_usd')),market_rank=format_market_rank(entry.get('rank')),
                  market_cap_usd=valid_cap(entry.get('market_cap_usd')),
                  market_reference_count=metadata.get('ranked_count'),metadata_date=metadata.get('fetched_at_utc',''),
                  earnings=earnings or {'status':'unknown','reason':'Historical earnings schedules cannot be reconstructed'},
                  chart=chart(stock,day,config))
    return clean(result)


def build_replay(backtest,config,days=20):
    from pullback_v2_backtest import raw
    directory=Path(backtest); target=ROOT/'output/pullback_v2/ui'; target.mkdir(parents=True,exist_ok=True)
    from pullback_v2.publishing import copy_assets
    copy_assets(target)
    observations=pd.read_csv(directory/'raw_observations.csv.gz')
    frequency=pd.read_csv(directory/'daily_frequency.csv'); coverage=pd.read_csv(directory/'daily_coverage.csv')
    market=pd.read_csv(directory/'market.csv').set_index('MarketDate')
    metadata=reference(); sessions=Sessions(); stocks={}; index=[]
    for day in frequency.MarketDate.tail(days):
        rows=observations.loc[observations.MarketDate.eq(day)].to_dict('records')
        ranked=select(rows,config['common']['maximum_selected']); chosen,view=select_groups(ranked,metadata); cards=[]
        for row in chosen:
            ticker=row['Ticker']
            if ticker not in stocks: stocks[ticker]=Series(ticker,raw(ticker)[0],sessions,config)
            cards.append(card(row,stocks[ticker],day,config,metadata))
        cov=coverage.loc[coverage.MarketDate.eq(day)].iloc[0]; m=market.loc[day]
        snapshot=dict(schema=1,mode='historical_replay',market_date=day,
                      generated_at_utc=pd.Timestamp.now(tz='UTC').isoformat(),config_hash=config_hash(config),code_hash=code_hash(),
                      snapshot_id=f"replay:{config_hash(config)[:12]}:{day}",candidates=len(ranked),selected=cards,display_selection=view,
                      baseline_selected_tickers=[row['Ticker'] for row in ranked if row['Selected']],
                      full_universe=True,healthy=bool(cov.Present/cov.Universe>=config['data']['minimum_success_rate']),
                      quality_count=int(cov.Quality),price_present_count=int(cov.Present),universe_count=int(cov.Universe),
                      quality_rate=float(cov.Quality/cov.Universe),price_present_rate=float(cov.Present/cov.Universe),
                      market=dict(regime=m.Regime,close=float(m.SPYClose),sma50=float(m.SPYSMA50)),
                      metadata_date=metadata.get('fetched_at_utc',''),forward_eligible=False)
        validate_snapshot(snapshot)
        filename=f'replay-{day}.json'; write(target/'snapshots'/filename,snapshot)
        index.append(dict(date=day,file=f'snapshots/{filename}',mode='historical_replay',count=len(cards)))
    write(target/'index.json',dict(snapshots=index,default=index[-1]['file']))
    return dict(days=len(index),cards=sum(d['count'] for d in index),output=str(target))
