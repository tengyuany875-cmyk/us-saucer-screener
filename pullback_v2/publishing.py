"""Prepare an isolated Pages directory. No git or remote side effects here."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
from site_navigation import add_navigation

from pullback_data import Sessions
from pullback_v2.core import ROOT, config_hash, load_config
from pullback_v2.artifacts import write, code_hash
from pullback_v2.market_cap_view import validate_snapshot, rules_hash
from pullback_v2.freshness import with_calendar

WORK = ROOT / 'output/pullback_v2'
ASSETS = {'ui.html': 'index.html', 'ui.css': 'ui.css', 'reviews.js': 'reviews.js', 'freshness.js': 'freshness.js', 'ui.js': 'ui.js'}


def copy_assets(destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for source, target in ASSETS.items():
        if source=='ui.html':
            html=(ROOT/'pullback_v2'/source).read_text(encoding='utf-8')
            for asset in ASSETS:
                if asset.endswith(('.js','.css')):
                    digest=hashlib.sha256((ROOT/'pullback_v2'/asset).read_bytes()).hexdigest()[:12]
                    html=html.replace(f'"{asset}"',f'"{asset}?v={digest}"')
            (destination/target).write_text(add_navigation(html,active='daily',prefix='../'),encoding='utf-8')
        else:
            shutil.copyfile(ROOT / 'pullback_v2' / source, destination / target)


def publish_snapshot(snapshot, destination, status, keep=40):
    """Only a full, quality-passed live scan may advance the default date."""
    destination = Path(destination)
    if not snapshot.get('healthy') or not snapshot.get('full_universe') or snapshot.get('mode') != 'live_trial':
        raise ValueError('Only healthy full-universe live snapshots may be published')
    n, present, quality = (snapshot[k] for k in ['universe_count', 'price_present_count', 'quality_count'])
    if not 0 <= quality <= present <= n or n <= 0 or present/n < .95:
        raise ValueError('Acquisition counts do not pass the 95% publication gate')
    if abs(snapshot['price_present_rate']-present/n)>1e-9 or abs(snapshot['quality_rate']-quality/n)>1e-9:
        raise ValueError('Inconsistent acquisition rates')
    cards = snapshot['selected']
    validate_snapshot(snapshot)
    for card in cards:
        if not card['chart'] or card['chart'][-1]['date']!=snapshot['market_date'] or any(b['date']>snapshot['market_date'] for b in card['chart']):
            raise ValueError('Chart date does not match the decision date')
    copy_assets(destination)
    filename = f"snapshots/live-{snapshot['market_date']}.json"
    write(destination / filename, snapshot)
    index_path = destination / 'index.json'
    index = json.loads(index_path.read_text(encoding='utf-8')) if index_path.exists() else {'snapshots': []}
    index['snapshots'] = [s for s in index['snapshots'] if s['file'] != filename and s['mode'] == 'live_trial']
    index['snapshots'].append(dict(date=snapshot['market_date'], file=filename, mode='live_trial', count=len(snapshot['selected'])))
    index['snapshots'] = sorted(index['snapshots'], key=lambda s: s['date'])[-keep:]
    index['default'] = max(index['snapshots'], key=lambda s: s['date'])['file']
    write(index_path, with_calendar(index, load_config()))
    # Remove only our named obsolete snapshot files, never arbitrary paths.
    retained = {s['file'] for s in index['snapshots']}
    for path in (destination / 'snapshots').glob('live-????-??-??.json'):
        if f'snapshots/{path.name}' not in retained:
            path.unlink()
    report = WORK / 'report.html'
    if report.exists():
        shutil.copyfile(report, destination / 'report.html')
    elif not (destination / 'report.html').exists():
        (destination / 'report.html').write_text('<!doctype html><html lang="ja"><meta charset="utf-8"><title>検証結果</title><p>検証資料は準備中です。</p><a href="./">戻る</a></html>', encoding='utf-8')
    write(destination / 'status.json', status)


def update(config, destination, force=False, scanner=None, now=None, refresh_metadata=True):
    """A failed scan updates status only, leaving the last healthy date intact."""
    from pullback_v2_app import scan
    from pullback_v2.network import verified_session
    now = now or datetime.now(timezone.utc)
    destination = Path(destination)
    day = Sessions().last_completed(now, config['data']['close_delay_minutes'])
    existing = None
    try:
        index = json.loads((destination / 'index.json').read_text(encoding='utf-8'))
        existing = json.loads((destination / index['default']).read_text(encoding='utf-8'))
    except (OSError, ValueError, KeyError):
        pass
    status = dict(expected_market_date=day, checked_at_utc=now.isoformat(), status='pending')
    if (existing and existing.get('market_date') == day and existing.get('healthy') and
        existing.get('config_hash') == config_hash(config) and existing.get('code_hash') == code_hash() and
        existing.get('display_selection',{}).get('rules_hash') == rules_hash() and not force):
        status['status'] = 'current'
        copy_assets(destination)
        write(destination / 'index.json', with_calendar(index, config))
        write(destination / 'status.json', status)
        return status
    try:
        if refresh_metadata:
            try:
                from pullback_v2.metadata import fetch
                fetch(WORK / 'reference/current_metadata.json')
            except Exception as exc:
                # Missing cap/sector metadata never suppresses a valid chart.
                status['metadata_warning'] = f'{type(exc).__name__}: {exc}'
        if scanner:
            snapshot = scanner(config)
        else:
            with verified_session() as session:
                snapshot = scan(config, session=session)
        status.update(price_present_rate=snapshot['price_present_rate'], quality_rate=snapshot['quality_rate'], seconds=snapshot['seconds'])
        if snapshot['market_date'] != day or not snapshot['healthy'] or not snapshot['full_universe']:
            raise ValueError('Latest full-universe scan did not pass acquisition quality checks')
        status['status'] = 'updated'
        publish_snapshot(snapshot, destination, status)
    except Exception as exc:
        status.update(status='failed', error=f'{type(exc).__name__}: {exc}')
        # No historical replay is ever substituted for today's live results.
        copy_assets(destination)
        write(destination / 'status.json', status)
    write(WORK / 'update_status.json', status)
    return status
