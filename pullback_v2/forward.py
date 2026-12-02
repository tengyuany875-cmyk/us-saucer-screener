"""Manual, immutable forward outcomes. Never reads subjective reviews."""
from datetime import datetime, timezone
import hashlib
import json
import numpy as np
import pandas as pd
from pullback_backtest_engine import Series
from pullback_data import Sessions
from pullback_v2.core import ROOT, load_config, config_hash
from pullback_v2.artifacts import write, code_hash
from pullback_v2.evaluation import returns, stats


def evaluate():
    config=load_config(); work=ROOT/'output/pullback_v2'; cache=work/'cache/live'; sessions=Sessions()
    observations=[]; observed_days=set()
    for path in sorted((work/'forward/snapshots').glob('*/*.json')):
        snap=json.loads(path.read_text(encoding='utf-8'))
        if not snap.get('forward_eligible') or snap['config_hash']!=config_hash(config) or snap['code_hash']!=code_hash(): continue
        observed_days.add(snap['market_date'])
        candidates=work/'observations/live'/path.parent.name/path.stem/'all_candidates.json'
        if not candidates.exists(): candidates=work/'forward/candidates'/path.parent.name/f'{path.stem}.json'
        if not candidates.exists(): raise ValueError('Forward receipt is missing the independent full candidate archive')
        for candidate in json.loads(candidates.read_text(encoding='utf-8')):
            for event in candidate['TypeDetails']:
                observations.append({**event,'Selected':candidate['Selected'],'Rank':candidate['Rank'],'ObservedAt':snap['generated_at_utc'],'Receipt':str(path.relative_to(work))})
    if not observations:
        result={'status':'no_signals_yet' if observed_days else 'waiting_for_eligible_future_snapshots',
                'observed_days':len(observed_days),'target_sessions':config['evaluation']['forward_sessions'],
                'completed_events':0,'subjective_reviews_used':False}
        write(work/'objective/forward/status.json',result); return result
    data=pd.DataFrame(observations).sort_values(['MarketDate','ObservedAt']).drop_duplicates('EventID')
    def verified_raw(ticker):
        path=cache/f'{ticker}.csv'; digest=hashlib.sha256(path.read_bytes()).hexdigest()
        meta=json.loads((cache/f'{ticker}.json').read_text(encoding='utf-8'))
        if digest!=meta['sha256']: raise ValueError(f'{ticker}: live outcome source hash mismatch')
        return pd.read_csv(path,index_col='Date',parse_dates=True),digest
    sraw,spy_digest=verified_raw('SPY'); spy=Series('SPY',sraw,sessions,config)
    records=[]; sources={'SPY':spy_digest}; latest=str(spy.dates[-1].date())
    for ticker,group in data.groupby('Ticker'):
        source,sources[ticker]=verified_raw(ticker)
        stock=Series(ticker,source,sessions,config)
        # Align on the SPY calendar and leave immature outcomes pending.
        future=returns(stock,spy,config['evaluation']['horizons'],config['evaluation']['cost_bps_per_side'])
        for row in group.to_dict('records'):
            position=stock.dates.get_indexer([row['MarketDate']])[0]
            if position<0:
                row.update({f'Status{h}':'missing_prices' for h in config['evaluation']['horizons']})
                row.update({f'{key}{h}':np.nan for h in config['evaluation']['horizons'] for key in ['Net','SPY','Excess','MFE','MAE']})
            else: row.update({k:v[position] for k,v in future.items()})
            records.append(row)
    outcomes=pd.DataFrame(records); stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target=work/'objective/forward'/stamp; target.mkdir(parents=True,exist_ok=False)
    outcomes.to_csv(target/'outcomes.csv.gz',index=False)
    summary={kind:{str(h):stats(part,h) for h in config['evaluation']['horizons']} for kind,part in outcomes.groupby('Type')}
    manifest=dict(status='evaluated',as_of=latest,rows=len(outcomes),observed_days=len(observed_days),
                  target_sessions=config['evaluation']['forward_sessions'],subjective_reviews_used=False,summary=summary,
                  source_hashes=sources,config_hash=config_hash(config),code_hash=code_hash(),receipt_mode='forward_only')
    write(target/'manifest.json',manifest); write(work/'objective/forward/status.json',dict(status='evaluated',last_run=str(target),as_of=latest))
    return dict(rows=len(outcomes),as_of=latest,output=str(target))
