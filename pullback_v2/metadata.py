"""Optional *current* sector/cap metadata. Never a historical feature."""
from datetime import datetime, timezone
import json
from pathlib import Path
from urllib.request import Request, urlopen
from market_caps import SOURCE_URL, build_snapshot, _symbol


def fetch(path):
    request=Request(SOURCE_URL,headers={'Accept':'application/json','User-Agent':'us-saucer-screener/1.0'})
    with urlopen(request,timeout=30) as response: payload=json.load(response)
    stamp=datetime.now(timezone.utc).isoformat(); cap=build_snapshot(payload,stamp)
    entries=cap['entries']
    for row in payload['data']['rows']:
        ticker=_symbol(row.get('symbol'))
        if ticker in entries:
            entries[ticker].update(sector=row.get('sector') or '不明',name=row.get('name') or ticker)
    value={**cap,'vintage_warning':'Current classification only; not point-in-time market caps or sector membership. Used for cap-group display; excluded from detector features, baseline rank and matched controls.'}
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    return dict(entries=len(entries),sectors=sum(e['sector']!='不明' for e in entries.values()),fetched_at_utc=stamp)


if __name__=='__main__':
    print(fetch('output/pullback_v2/reference/current_metadata.json'))
