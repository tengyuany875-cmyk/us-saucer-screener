"""V2 data capture, static site preparation and loopback review server."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import time
from urllib.parse import urlsplit,parse_qs
import pandas as pd

from pullback_data import Sessions, DailyData, daily_universe, earnings
from pullback_backtest_engine import Series
from pullback_v2.core import ROOT, load_config, config_hash, Detector, Features, select
from pullback_v2.artifacts import write, clean, code_hash, card, reference, build_replay
from pullback_v2.storage import Reviews, immutable_snapshot, forward_eligibility
from pullback_v2.market_cap_view import select_groups, validate_snapshot

WORK=ROOT/'output/pullback_v2'; UI=WORK/'ui'


def freeze(config):
    path=WORK/f'forward/cohorts/{code_hash()}.json'
    if path.exists():
        saved=json.loads(path.read_text(encoding='utf-8'))
        if saved['config_hash']!=config_hash(config) or saved['code_hash']!=code_hash():
            raise ValueError('Frozen detector differs. Create a new version/cohort; do not overwrite prospective evidence.')
        return saved
    value=dict(config_hash=config_hash(config),code_hash=code_hash(),frozen_at_utc=datetime.now(timezone.utc).isoformat(),
               sessions=config['evaluation']['forward_sessions'],status='waiting_for_first_future_session_close',
               note='Only full healthy live snapshots whose signal close follows this freeze are prospective. Trial ratings never affect ranks.')
    write(path,value); return value


def scan(config,as_of=None,offline=False,session=None):
    started=time.perf_counter(); start_hash=code_hash(); now=datetime.now(timezone.utc); sessions=Sessions(); cohort=freeze(config)
    day=as_of or sessions.last_completed(now,config['data']['close_delay_minutes'])
    if day!=sessions.last_completed(now,config['data']['close_delay_minutes']):
        raise ValueError('scan accepts only the latest completed session. Use replay for past dates.')
    from pullback_v2.network import downloader
    from pullback_v2.live_data import IncrementalData
    root=WORK/'cache/live'; data=IncrementalData(root,config,sessions,day,offline=offline,
        downloader=downloader(session) if session else None,seed_roots=[ROOT/'cache/daily'])
    universe=daily_universe(root,config,now,offline=offline); tickers=universe.Ticker.tolist()
    spy_quote=next(data.fetch(['SPY']))
    if spy_quote.status!='ok': raise RuntimeError(f'SPY data quality: {spy_quote.status}: {spy_quote.message}; no candidate snapshot saved')
    spy_raw=pd.read_csv(root/'SPY.csv',index_col='Date',parse_dates=True)
    spy=Series('SPY',spy_raw,sessions,config)
    observations=[]; stocks={}; statuses=[]; changes=[]
    for quote in data.fetch(tickers):
        status=dict(Ticker=quote.ticker,Status=quote.status,PriceSuccess=quote.price_success)
        if quote.status=='ok':
            try:
                raw=pd.read_csv(root/f'{quote.ticker}.csv',index_col='Date',parse_dates=True)
                if 'Stock Splits' not in raw: raise ValueError('Split history missing')
                stock=Series(quote.ticker,raw,sessions,config); features=Features(stock,spy,config); detector=Detector(quote.ticker,config)
                latest=[]
                for t in range(len(raw)):
                    rows=detector.step(features,t)
                    if str(stock.dates[t].date())==day: latest=rows
                observations.extend(latest)
                if latest: stocks[quote.ticker]=stock
                changes.extend([r for r in detector.transitions if r['MarketDate']==day])
            except (OSError,ValueError,KeyError) as exc: status.update(Status='invalid_data',PriceSuccess=False,Error=str(exc))
        statuses.append(status)
    ranked=select(observations,config['common']['maximum_selected'])
    present=sum(s['PriceSuccess'] for s in statuses); quality=sum(s['Status']=='ok' for s in statuses)
    healthy=present/len(tickers)>=config['data']['minimum_success_rate']
    metadata=reference(); selected,view=select_groups(ranked,metadata); cards=[]
    # Earnings are warning labels only; failed schedules do not remove a chart.
    ec={**config,'rules':{'holding_sessions':config['reference']['earnings_sessions']}}
    for row in selected:
        info=earnings(row['Ticker'],root,ec,sessions,day,datetime.now(timezone.utc),offline=offline)
        cards.append(card(row,stocks[row['Ticker']],day,config,metadata,info))
    if code_hash()!=start_hash: raise RuntimeError('Detector source changed during the scan; rerun against a frozen version')
    stamp=datetime.now(timezone.utc).isoformat(); last=spy.full.iloc[-1]
    old=max(0,len(spy.full)-21); slope=float(last.SMAFast/spy.full.SMAFast.iloc[old]-1)
    market='up' if last.Close>last.SMAFast and slope>.01 else 'down' if last.Close<last.SMAFast and slope<-.01 else 'sideways'
    snapshot=dict(schema=1,mode='live_trial',market_date=day,generated_at_utc=stamp,session_close_utc=sessions.calendar.session_close(day).isoformat(),
                  next_entry_open_utc=sessions.calendar.session_open(sessions.following(day,1)[0]).isoformat(),
                  config_hash=config_hash(config),code_hash=code_hash(),snapshot_id=f"live:{config_hash(config)[:12]}:{day}:{stamp}",
                  candidates=len(ranked),selected=cards,display_selection=view,
                  baseline_selected_tickers=[row['Ticker'] for row in ranked if row['Selected']],
                  full_universe=True,healthy=healthy,universe_count=len(tickers),
                  quality_count=quality,price_present_count=present,quality_rate=quality/len(tickers),price_present_rate=present/len(tickers),
                  market=dict(regime=market,close=float(last.Close),sma50=float(last.SMAFast)),metadata_date=metadata.get('fetched_at_utc',''),
                  acquisition=data.stats,seconds=time.perf_counter()-started)
    snapshot['forward_eligible']=forward_eligibility(snapshot,cohort)
    receipt=immutable_snapshot(WORK/'observations/live',clean(snapshot))
    run=receipt.parent/receipt.stem; run.mkdir(exist_ok=True)
    write(run/'all_candidates.json',ranked); pd.DataFrame(statuses).to_csv(run/'data_status.csv',index=False)
    pd.DataFrame(changes).to_csv(run/'transitions.csv',index=False)
    if snapshot['forward_eligible']:
        immutable_snapshot(WORK/'forward/snapshots',clean(snapshot))
        # Durable alongside prospective receipts, independent of cache eviction.
        write(WORK/'forward/candidates'/day/f'{receipt.stem}.json',ranked)
    # Degraded scans remain receipts but never replace the trial's last healthy
    # snapshot or become evidence of a zero-candidate day.
    if healthy:
        validate_snapshot(snapshot)
        from pullback_v2.publishing import copy_assets
        copy_assets(UI)
        name=f'snapshots/live-{day}.json'; write(UI/name,snapshot)
        index=json.loads((UI/'index.json').read_text(encoding='utf-8')) if (UI/'index.json').exists() else {'snapshots':[]}
        index['snapshots']=[s for s in index['snapshots'] if s.get('file')!=name]
        index['snapshots'].append(dict(date=day,file=name,mode='live_trial',count=len(cards))); index['default']=name
        write(UI/'index.json',index)
    print(json.dumps(clean({k:v for k,v in snapshot.items() if k!='selected'}),ensure_ascii=False,indent=2),flush=True)
    return snapshot


def serve(port,review_db=None):
    database=Reviews(review_db or WORK/'subjective/reviews.sqlite')
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self,*args,**kwargs): super().__init__(*args,directory=str(UI),**kwargs)
        def json(self,status,value):
            body=json.dumps(clean(value),ensure_ascii=False,allow_nan=False).encode()
            self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        def allowed(self):
            # Localhost-only binding plus Host/Origin checks avoid accepting
            # cross-site writes into a user's persistent review journal.
            hosts={f'127.0.0.1:{port}',f'localhost:{port}'}
            if self.headers.get('Host') not in hosts: return False
            origin=self.headers.get('Origin')
            return not origin or origin in {f'http://{h}' for h in hosts}
        def snapshot(self,identity):
            for path in (UI/'snapshots').glob('*.json'):
                value=json.loads(path.read_text(encoding='utf-8'))
                if value.get('snapshot_id')==identity: return value
            raise ValueError('Snapshot not found')
        def do_GET(self):
            if not self.allowed(): return self.json(403,{'error':'Local origin required'})
            parsed=urlsplit(self.path)
            if parsed.path=='/api/reviews':
                return self.json(200,database.list(parse_qs(parsed.query).get('snapshot',[None])[0]))
            if parsed.path=='/api/reviews/export': return self.json(200,{'kind':'subjective_reviews_only','reviews':database.list()})
            if parsed.path.startswith('/api/'): return self.json(404,{'error':'Unknown API'})
            if parsed.path=='/index.html':
                # The standalone local V2 server also serves the weekly link.
                body=(ROOT/'docs/index.html').read_bytes()
                self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
                return
            if parsed.path in {'/daily-v2','/daily-v2/'}:
                self.send_response(302); self.send_header('Location','/'); self.end_headers()
                return
            return super().do_GET()
        def do_POST(self):
            if not self.allowed(): return self.json(403,{'error':'Local origin required'})
            if self.path!='/api/reviews': return self.json(404,{'error':'Unknown API'})
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0<length<=10000 or self.headers.get_content_type()!='application/json': raise ValueError('Invalid request body')
                body=json.loads(self.rfile.read(length)); snap=self.snapshot(body['snapshot'])
                if body['ticker'] not in {c['Ticker'] for c in snap['selected']}: raise ValueError('Ticker is outside this snapshot')
                database.add(body['snapshot'],body['ticker'],body['rating'],body.get('note',''),body['request_id'])
                return self.json(200,{'saved':True})
            except (ValueError,KeyError,TypeError,json.JSONDecodeError) as exc: return self.json(400,{'error':str(exc)})
    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    print(f'Local V2: http://127.0.0.1:{port}/ ; reviews: {database.path}',flush=True)
    server.serve_forever()


def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='command',required=True)
    b=sub.add_parser('build'); b.add_argument('--backtest',default='output/pullback_v2/backtest/verified'); b.add_argument('--days',type=int,default=20)
    s=sub.add_parser('serve'); s.add_argument('--port',type=int,default=8770); s.add_argument('--review-db')
    s=sub.add_parser('scan'); s.add_argument('--as-of'); s.add_argument('--offline',action='store_true')
    sub.add_parser('freeze'); sub.add_parser('evaluate-forward')
    u=sub.add_parser('update'); u.add_argument('--destination',default='output/pullback_v2/public-preview'); u.add_argument('--force',action='store_true')
    args=p.parse_args(); config=load_config()
    if args.command=='build': print(build_replay(ROOT/args.backtest,config,args.days))
    elif args.command=='serve': serve(args.port,args.review_db)
    elif args.command=='freeze': print(freeze(config))
    elif args.command=='evaluate-forward':
        from pullback_v2.forward import evaluate
        print(evaluate())
    elif args.command=='scan':
        from pullback_v2.network import verified_session
        with verified_session() as session: scan(config,args.as_of,args.offline,session)
    elif args.command=='update':
        from pullback_v2.publishing import update
        result=update(config,ROOT/args.destination,args.force)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if result['status']=='failed': raise SystemExit(1)


if __name__=='__main__': main()
