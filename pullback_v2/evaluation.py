"""Evaluation-only helpers. Never imported by the detector."""
from __future__ import annotations
import numpy as np
import pandas as pd


def returns(stock, spy, horizons, cost_bps):
    """Outcomes indexed by signal bar; entry is the next NYSE session open.

    No date gaps are compressed. Missing bars and zero volume are distinguished
    from right-censored (pending) outcomes. Extrema include the entry day.
    """
    calendar=spy.dates; positions=calendar.get_indexer(stock.dates); n=len(calendar)
    ix=stock.dates.get_indexer(calendar); safe=np.maximum(ix,0)
    good=(ix>=0)&stock.valid[safe]&spy.valid
    tradable=(stock.volume[safe]>0)&(spy.volume>0)
    bad=np.r_[0,np.cumsum(~good)]; halted=np.r_[0,np.cumsum(~tradable)]
    result={}; fee=cost_bps/10000
    for h in horizons:
        entry=np.minimum(positions+1,n-1); exit_=np.minimum(positions+h,n-1)
        pending=(positions<0)|(positions+h>=n)
        missing=(bad[exit_+1]!=bad[entry]); halt=(halted[exit_+1]!=halted[entry])
        status=np.where(pending,'pending',np.where(missing,'missing_prices',np.where(halt,'not_tradable','complete')))
        o=stock.full.Open.to_numpy()[safe[entry]]; c=stock.close[safe[exit_]]
        net=(c*(1-fee)/(o*(1+fee))-1)*100
        snet=(spy.close[exit_]*(1-fee)/(spy.full.Open.to_numpy()[entry]*(1+fee))-1)*100
        highest=np.full(len(positions),-np.inf); lowest=np.full(len(positions),np.inf)
        for d in range(1,h+1):
            p=safe[np.minimum(positions+d,n-1)]
            highest=np.maximum(highest,stock.high[p]); lowest=np.minimum(lowest,stock.low[p])
        values=dict(Net=net,SPY=snet,Excess=net-snet,MFE=np.maximum(0,(highest/o-1)*100),MAE=np.minimum(0,(lowest/o-1)*100))
        result[f'Status{h}']=status
        for key,v in values.items():
            v=np.asarray(v,float); v[status!='complete']=np.nan; result[f'{key}{h}']=v
    return result


def stats(frame, h=5):
    values=frame[f'Net{h}'].dropna(); count=len(values)
    wins=values[values>0].sum(); losses=-values[values<0].sum()
    return dict(Observations=len(frame),Complete=count,Mean=float(values.mean()) if count else None,
                Median=float(values.median()) if count else None,WinRate=float((values>0).mean()*100) if count else None,
                PF=float(wins/losses) if losses else None,Excess=float(frame[f'Excess{h}'].mean()) if count else None,
                MFE=float(frame[f'MFE{h}'].mean()) if count else None,MAE=float(frame[f'MAE{h}'].mean()) if count else None)


def block_ci(frame, value='Net5', repetitions=2000, block=20, seed=42, calendar=None):
    """Calendar-time blocks retain cross-sectional dependence and zero days.

    Returns an event-weighted mean interval, not an investable portfolio CI.
    Fixed contiguous blocks are sampled with replacement. Two-sided percentile.
    """
    data=frame.loc[frame[value].notna(),['MarketDate',value]]
    if data.empty: return [None,None]
    calendar=pd.Index(calendar if calendar is not None else sorted(frame.MarketDate.unique()))
    by=data.groupby('MarketDate')[value].agg(['sum','count']).reindex(calendar,fill_value=0)
    numbers=np.arange(len(by))//block
    sums=by['sum'].groupby(numbers).sum().to_numpy(); counts=by['count'].groupby(numbers).sum().to_numpy()
    rng=np.random.default_rng(seed); draws=rng.integers(0,len(sums),size=(repetitions,len(sums)))
    numerator=sums[draws].sum(axis=1); denominator=counts[draws].sum(axis=1)
    means=np.divide(numerator,denominator,out=np.full(repetitions,np.nan),where=denominator>0)
    return np.nanpercentile(means,[2.5,97.5]).tolist()


def match_controls(candidates, pool, config):
    """Today's information only; no sector vintage or future availability filter."""
    r=config['matching']; results=[]
    feature=['ADV20','ATRPct','RS63','Slope20']
    controls_by_date={d:g.reset_index(drop=True) for d,g in pool.loc[~pool.Candidate].groupby('MarketDate',sort=False)}
    for date, group in candidates.groupby('MarketDate',sort=False):
        controls=controls_by_date.get(date,pd.DataFrame())
        if controls.empty: continue
        x=controls[feature].to_numpy(float)
        for _,row in group.iterrows():
            v=row[feature].to_numpy(float)
            with np.errstate(divide='ignore',invalid='ignore'):
                distance=np.c_[np.log(x[:,0]/v[0])/np.log(r['adv_ratio']),
                               np.log(x[:,1]/v[1])/np.log(r['atr_ratio']),
                               (x[:,2]-v[2])/r['rs_difference_pp'],(x[:,3]-v[3])/r['slope_difference_pp']]
            eligible=np.isfinite(distance).all(axis=1)&(np.abs(distance)<=1).all(axis=1)
            indexes=np.flatnonzero(eligible)
            # Ticker order breaks exact distance ties reproducibly.
            indexes=sorted(indexes,key=lambda k:(float(np.sum(distance[k]**2)),controls.Ticker.iloc[k]))[:r['controls']]
            matched=len(indexes)>=r['minimum_controls']
            record=dict(EventID=row.EventID,MarketDate=date,Ticker=row.Ticker,Type=row.Type,
                        Controls=len(indexes),Matched=matched,ControlTickers='|'.join(controls.Ticker.iloc[indexes]) if matched else '')
            for h in config['evaluation']['horizons']:
                c=controls.iloc[indexes][f'Net{h}'] if matched else pd.Series(dtype=float)
                # Require the already-selected controls to have all outcomes;
                # do not replace unavailable future data with a better control.
                mean=float(c.mean()) if matched and c.notna().all() else np.nan
                record[f'ControlNet{h}']=mean
                record[f'Difference{h}']=row[f'Net{h}']-mean
            results.append(record)
    return pd.DataFrame(results)
