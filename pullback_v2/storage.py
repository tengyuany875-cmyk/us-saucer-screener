"""Local subjective reviews and immutable prospective snapshots are separate."""
from __future__ import annotations
from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3

RATINGS=('◎','○','△','×','')


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


class Reviews:
    def __init__(self,path):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot TEXT NOT NULL,
                ticker TEXT NOT NULL, rating TEXT NOT NULL, note TEXT NOT NULL,
                observed_at TEXT NOT NULL, request_id TEXT UNIQUE NOT NULL)''')

    @contextmanager
    def connection(self):
        db=sqlite3.connect(self.path,timeout=15)
        try:
            with db: yield db
        finally: db.close()

    def add(self,snapshot,ticker,rating,note,request_id):
        if rating not in RATINGS or not isinstance(note,str) or len(note)>1000:
            raise ValueError('Invalid rating or note (maximum 1000 characters)')
        if not isinstance(request_id,str) or not 8<=len(request_id)<=100: raise ValueError('Invalid request id')
        observed=datetime.now(timezone.utc).isoformat()
        with self.connection() as db:
            old=db.execute('SELECT snapshot,ticker,rating,note FROM reviews WHERE request_id=?',(request_id,)).fetchone()
            if old:
                if old!=(snapshot,ticker,rating,note): raise ValueError('Request id reused with different review')
                return
            db.execute('INSERT INTO reviews(snapshot,ticker,rating,note,observed_at,request_id) VALUES(?,?,?,?,?,?)',
                       (snapshot,ticker,rating,note,observed,request_id))

    def list(self,snapshot=None):
        with self.connection() as db:
            db.row_factory=sqlite3.Row
            if snapshot is None: rows=db.execute('SELECT * FROM reviews ORDER BY id').fetchall()
            else: rows=db.execute('SELECT * FROM reviews WHERE snapshot=? ORDER BY id',(snapshot,)).fetchall()
        return [dict(r) for r in rows]


def immutable_snapshot(root,snapshot):
    """Content-addressed receipt; never overwrite a historical observation."""
    body=canonical(snapshot); digest=hashlib.sha256(body.encode()).hexdigest()
    path=Path(root)/snapshot['market_date']/f'{digest}.json'; path.parent.mkdir(parents=True,exist_ok=True)
    try:
        with path.open('x',encoding='utf-8') as file: file.write(body)
    except FileExistsError:
        if path.read_text(encoding='utf-8')!=body: raise ValueError('Snapshot integrity error')
    return path


def forward_eligibility(snapshot,cohort):
    """The signal close must follow the frozen-code decision time.

    Historical replays can never be promoted to prospective evidence. A full
    healthy scan is required, and freeze/config fingerprints must agree.
    """
    if snapshot.get('mode')!='live_trial': return False
    if snapshot.get('config_hash')!=cohort['config_hash'] or snapshot.get('code_hash')!=cohort['code_hash']: return False
    if not snapshot.get('healthy') or not snapshot.get('full_universe'): return False
    observed=datetime.fromisoformat(snapshot['generated_at_utc'])
    close=datetime.fromisoformat(snapshot['session_close_utc'])
    entry_open=datetime.fromisoformat(snapshot['next_entry_open_utc'])
    frozen=datetime.fromisoformat(cohort['frozen_at_utc'])
    return frozen<close<=observed<entry_open
