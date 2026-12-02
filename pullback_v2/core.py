"""Causal features, independent episodes and deterministic top-20 selection.

All prices use the same adjusted units. Anchor levels and ATR are frozen when
observed. Outcomes are deliberately absent from the detection interface.
"""
from __future__ import annotations
import hashlib
import json
import math
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
TYPES = ("shallow", "deep", "retest")
LABELS = {"shallow":"浅い押し目", "deep":"深い押し目", "retest":"ブレイク後リテスト"}


def load_config(path=None):
    config = json.loads(Path(path or ROOT / 'pullback_v2_config.json').read_text(encoding='utf-8'))
    if config['common']['maximum_selected'] > 20 or config['common']['maximum_selected'] < 1:
        raise ValueError('The review limit must be 1..20')
    return config


def config_hash(config):
    return hashlib.sha256(json.dumps(config,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def quality(stock):
    t = np.arange(len(stock.dates)); minimum = stock.config['data']['minimum_history']
    previous = np.maximum(t-minimum+1,0)
    return ((t-stock.starts+1>=minimum) & (stock.volume>0)
            & (stock.bad_prefix[t+1]==stock.bad_prefix[stock.starts])
            & (stock.calendar_positions[t]>=0) & (stock.calendar_positions[previous]>=0)
            & (stock.calendar_positions[t]-stock.calendar_positions[previous]==minimum-1))


def window_ema(values, starts, span):
    """EMA with its seed at each causal 760-calendar-day window start."""
    t=np.arange(len(values)); full=pd.Series(values).ewm(span=span,adjust=False).mean().to_numpy()
    result=full+(1-2/(span+1))**(t-starts)*(values[starts]-full[starts])
    result[t-starts+1<span]=np.nan
    return result


class Features:
    def __init__(self, stock, spy, config):
        self.stock,self.config=stock,config
        self.dates=stock.dates; n=len(self.dates); t=np.arange(n); start=stock.starts
        f=stock.full; i=config['indicators']
        self.c,self.h,self.l=stock.close,stock.high,stock.low
        self.o=f.Open.to_numpy(float); self.v=stock.volume
        self.nominal=stock.raw.Close.to_numpy(float)*stock.future_split
        self.scale=stock.future_split/stock.factor
        self.fast=f.SMAFast.to_numpy(float); self.slow=f.SMASlow.to_numpy(float)
        self.adv=f.DollarVolume.to_numpy(float)
        self.ema=window_ema(self.c,start,i['ema'])
        p=i['atr']; seeds=np.minimum(start+p-1,n-1); prefix=np.r_[0.,np.cumsum(stock.tr)]
        seed=(prefix[seeds+1]-prefix[start+1]+self.h[start]-self.l[start])/p
        af=f.ATR.to_numpy(float)
        self.atr=af+(1-1/p)**np.maximum(t-seeds,0)*(seed-af[seeds]); self.atr[t<seeds]=np.nan
        p=i['rsi']; seeds=np.minimum(start+p,n-1); parts=[]
        for raw,full in [(stock.gain,stock.wgain),(stock.loss,stock.wloss)]:
            prefix=np.r_[0.,np.cumsum(np.nan_to_num(raw))]
            seed=(prefix[seeds+1]-prefix[start+1])/p
            values=full+(1-1/p)**np.maximum(t-seeds,0)*(seed-full[seeds]); values[t<seeds]=np.nan
            parts.append(values)
        gain,loss=parts
        with np.errstate(divide='ignore',invalid='ignore'):
            self.rsi=100-100/(1+gain/loss)
        self.rsi[(loss==0)&(gain>0)]=100; self.rsi[(gain==0)&(loss>0)]=0; self.rsi[(gain==0)&(loss==0)]=50
        # MACD is reference-only. Compute the signal from the same causal window,
        # including the correction for its independently seeded two EMAs.
        e12=window_ema(self.c,start,12); e26=window_ema(self.c,start,26)
        self.macd=e12-e26
        full12=pd.Series(self.c).ewm(span=12,adjust=False).mean().to_numpy()
        full26=pd.Series(self.c).ewm(span=26,adjust=False).mean().to_numpy()
        m=full12-full26; sig=pd.Series(m).ewm(span=9,adjust=False).mean().to_numpy()
        d=t-start; b=1-2/10
        # Convolution for seeded EMA corrections: sum_{k=0}^d b^(d-k)*a^k.
        def conv(a): return (a**(d+1)-b**(d+1))/(a-b)
        self.macd_signal=(sig+b**d*(.2*m[start]-sig[start])
                          +.2*((self.c[start]-full12[start])*conv(1-2/13)
                               -(self.c[start]-full26[start])*conv(1-2/27)))
        self.macd_hist=self.macd-self.macd_signal
        sc=spy.full.Close.reindex(self.dates).to_numpy(float)
        self.rs={}
        for days in [20,63]:
            prev=np.maximum(t-days,0)
            with np.errstate(divide='ignore',invalid='ignore'):
                v=((self.c/self.c[prev])/(sc/sc[prev])-1)*100
            v[t<days]=np.nan; self.rs[days]=v
        prev=np.maximum(t-20,0)
        with np.errstate(divide='ignore',invalid='ignore'):
            self.slope=(self.fast/self.fast[prev]-1)*100
        self.q=quality(stock)
        sp=spy.dates.get_indexer(self.dates); safe=np.maximum(sp,0)
        self.spy_q=(sp>=0)&quality(spy)[safe]
        r=config['common']
        self.common=(self.q & (self.nominal>=r['minimum_price']) & (self.adv>=r['minimum_dollar_volume'])
                     & (self.c>self.slow) & (self.fast>self.slow) & np.isfinite(self.atr) & (self.atr>0))
        self.positions=sp

    def context(self,t):
        scale=float(self.scale[t])
        return dict(Ticker=self.stock.ticker,MarketDate=str(self.dates[t].date()),Price=float(self.nominal[t]),
                    RS63=float(self.rs[63][t]),RS20=float(self.rs[20][t]),ADV20=float(self.adv[t]),
                    ATRPct=float(self.atr[t]/self.c[t]*100),Slope20=float(self.slope[t]),
                    RSI=float(self.rsi[t]),MACDHistogram=float(self.macd_hist[t]*scale))


class Detector:
    """One chronological stream per ticker. Missing data suspends judgement."""
    def __init__(self, ticker, config):
        self.ticker,self.config=ticker,config
        self.digest=config_hash(config)[:12]
        self.active={}; self.dead=set(); self.transitions=[]; self.last={}

    def identity(self, kind, date):
        return f"{self.config['version']}:{self.digest}:{self.ticker}:{kind}:{date}"

    def transition(self,event,day,stage,reason=''):
        old=self.last.get(event['id'])
        if old!=stage:
            self.transitions.append(dict(Ticker=self.ticker,EventID=event['id'],Type=event['type'],
                                         MarketDate=day,From=old or 'unobserved',To=stage,Reason=reason))
            self.last[event['id']]=stage

    def end(self,kind,day,reason):
        event=self.active.pop(kind)
        self.dead.add(event['id']); self.transition(event,day,'ended',reason)

    def step(self, f, t):
        day=str(f.dates[t].date()); c,h,l,a=f.c[t],f.h[t],f.l[t],f.atr[t]
        # An absent/bad bar is not evidence that an event ended.
        if not f.q[t]: return []
        common=bool(f.common[t]); trend=bool(c>f.slow[t] and f.fast[t]>f.slow[t]); result=[]
        for kind in ['shallow','deep']:
            rules=self.config[kind]; look=rules['lookback']
            if t<look: continue
            highs=f.h[t-look:t]; anchor=t-1-int(np.argmax(highs[::-1]))
            e=self.active.get(kind)
            if e and e['anchor']!=anchor:
                self.end(kind,day,'anchor_changed'); e=None
            identity=self.identity(kind,str(f.dates[anchor].date()))
            if e is None and identity not in self.dead and common:
                e=dict(id=identity,type=kind,anchor=anchor,date=str(f.dates[anchor].date()),
                       level=float(f.h[anchor]),atr=float(f.atr[anchor]),low=float(np.min(f.l[anchor+1:t+1])))
                if not math.isfinite(e['atr']) or e['atr']<=0: continue
                self.active[kind]=e
            if e is None: continue
            e['low']=min(e['low'],float(l)); age=int(f.positions[t]-f.positions[e['anchor']])
            depth=(e['level']-e['low'])/e['atr']
            reason=('trend_failed' if not trend else 'new_high' if h>e['level'] else
                    'expired' if age>rules['age_max'] else 'depth_failed' if depth>rules['depth_max'] else '')
            if reason:
                self.end(kind,day,reason); continue
            center=f.ema[t] if kind=='shallow' else f.fast[t]
            eligible=(common and rules['age_min']<=age<=rules['age_max'] and rules['depth_min']<=depth<=rules['depth_max']
                      and center-rules['band_below']*a<=c<=center+rules['band_above']*a
                      and (kind!='shallow' or f.ema[t]>=f.fast[t]))
            if eligible: result.append(self.row(f,t,e,center,age,depth))
            else: self.transition(e,day,'inactive','shape_not_in_band')
        kind='retest'; r=self.config[kind]; e=self.active.get(kind); ended=False
        if e:
            age=int(f.positions[t]-f.positions[e['anchor']])
            reason=('trend_failed' if not trend else 'expired' if age>r['age_max'] else
                    'support_failed' if c<=e['level']-r['failure_atr']*e['atr'] else '')
            if reason:
                self.end(kind,day,reason); e=None; ended=True
            else:
                touch=(h>=e['level']-r['touch_atr']*e['atr'] and l<=e['level']+r['touch_atr']*e['atr'])
                if t>e['anchor'] and touch:
                    e['touch']=int(f.positions[t]); e.setdefault('touch_first',t)
                if 'touch_first' in e: e['low']=min(e.get('low',float(l)),float(l))
                eligible=(common and r['age_min']<=age<=r['age_max'] and 'touch' in e
                          and f.positions[t]-e['touch']<r['touch_days']
                          and e['level']-r['band_below']*e['atr']<=c<=e['level']+r['band_above']*e['atr'])
                if eligible: result.append(self.row(f,t,e,e['level'],age,None))
                else: self.transition(e,day,'inactive','waiting_for_retest')
        if e is None and not ended and common and t>=r['lookback']:
            level=float(np.max(f.h[t-r['lookback']:t]))
            if c>=level+r['breakout_atr']*a:
                e=dict(id=self.identity(kind,day),type=kind,anchor=t,date=day,level=level,atr=float(a),target=float(h))
                self.active[kind]=e; self.transition(e,day,'inactive','breakout_observed')
        return result

    def row(self,f,t,e,center,age,depth):
        c,a=f.c[t],f.atr[t]; scale=f.scale[t]
        stage='early_rebound' if c>f.h[t-1] and c>=center else 'forming'
        self.transition(e,str(f.dates[t].date()),stage,'shape_eligible')
        stop=e['low']-self.config['reference']['stop_buffer_atr']*e['atr']
        target=e.get('target',e['level'])
        rr=(target-c)/(c-stop) if target>c>stop else None
        return {**f.context(t), 'Type':e['type'],'EventID':e['id'],'AnchorDate':e['date'],
                'Stage':stage,'Age':age,'DepthATR':depth,'DrawdownPct':float((1-c/e['level'])*100),
                'SupportRecovered':bool(c>=center),'SupportDistanceATR':float(abs(c-center)/a),
                'Support':float(center*scale),'AnchorLevel':float(e['level']*scale),
                'AnchorATR':float(e['atr']*scale),'StopReference':float(stop*scale),
                'TargetReference':float(target*scale),'RR':float(rr) if rr is not None else None}


def rank_key(row):
    def desc(value): return -float(value) if value is not None and math.isfinite(float(value)) else math.inf
    distance=row.get('SupportDistanceATR')
    return (not row['SupportRecovered'],desc(row.get('RS63')),desc(row.get('ADV20')),
            float(distance) if distance is not None and math.isfinite(float(distance)) else math.inf,row['Ticker'])


def select(rows, limit=20):
    """Merge overlapping types before ranking; no type quotas or stage bonus."""
    grouped={}
    for row in rows: grouped.setdefault(row['Ticker'],[]).append(dict(row))
    merged=[]
    for ticker, options in grouped.items():
        representative=min(options,key=lambda r:(not r['SupportRecovered'],r['SupportDistanceATR'],TYPES.index(r['Type'])))
        merged.append({**representative,'Types':[k for k in TYPES if any(r['Type']==k for r in options)],
                       'Events':[r['EventID'] for r in options], 'TypeDetails':options})
    merged.sort(key=rank_key)
    for rank,row in enumerate(merged,1):
        row.update(Rank=rank,Selected=rank<=limit)
    return merged
