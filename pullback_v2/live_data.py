"""V2-only incremental Yahoo acquisition; V1 caches are read-only seeds.

Never splice split vintages. Uniform dividend adjustment changes can rebase
old Adj Close values; any inconsistent overlap triggers a complete refresh.
The inherited validation, bounded retry and circuit breaker still apply.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd

from app import extract_ticker_frame
from pullback_data import DailyData


def merge_window(old, new, start):
    required = ['Open', 'High', 'Low', 'Close', 'Adj Close', 'Volume', 'Stock Splits']
    if not set(required).issubset(new.columns) or not set(required).issubset(old.columns):
        raise ValueError('Missing price/action columns')
    if new.index.has_duplicates or old.index.has_duplicates or new.empty:
        raise ValueError('Empty or duplicate delta')
    overlap = old.index.intersection(new.index)
    if len(overlap) < 2 or new.index.max() < old.index.max():
        raise ValueError('Insufficient overlap')
    fields = ['Open', 'High', 'Low', 'Close', 'Volume', 'Stock Splits']
    if not np.allclose(old.loc[overlap, fields], new.loc[overlap, fields], rtol=1e-6, atol=1e-6):
        raise ValueError('Split or historical revision')
    if new.loc[new.index > old.index.max(), 'Stock Splits'].fillna(0).ne(0).any():
        raise ValueError('New split requires full window')
    ratio = new.loc[overlap, 'Adj Close'] / old.loc[overlap, 'Adj Close']
    if not np.isfinite(ratio).all() or (ratio <= 0).any() or not np.allclose(ratio, ratio.iloc[-1], rtol=1e-5):
        raise ValueError('Inconsistent adjustment revision')
    base = old.copy()
    base['Adj Close'] *= ratio.iloc[-1]
    merged = pd.concat([base.loc[~base.index.isin(new.index)], new]).sort_index()
    return merged.loc[merged.index >= pd.Timestamp(start)]


class IncrementalData(DailyData):
    def __init__(self, cache_dir, config, sessions, as_of, offline=False, downloader=None, seed_roots=()):
        runtime = deepcopy(config)
        # Acquisition settings do not alter detector thresholds/fingerprint.
        runtime['data'].update(threads=2, pause_seconds=2, retry_seconds=10)
        super().__init__(cache_dir, runtime, sessions, as_of, offline, downloader)
        self.provider = self.download
        self.download = self._download
        self.seed_roots = [self.root, *map(Path, seed_roots)]
        self.stats = dict(full=0, incremental=0, full_fallback=0)
        self.full_refresh = set()
        self.seed_refresh_dates = {}

    def seed(self, ticker):
        for root in self.seed_roots:
            try:
                path = root / f'{ticker}.csv'
                meta = json.loads((root / f'{ticker}.json').read_text(encoding='utf-8'))
                if meta['schema'] != 1 or meta['history_calendar_days'] != self.config['data']['history_calendar_days']:
                    continue
                if meta['as_of'] > self.as_of or hashlib.sha256(path.read_bytes()).hexdigest() != meta['sha256']:
                    continue
                frame = pd.read_csv(path, index_col='Date', parse_dates=True)
                floor = pd.Timestamp(self.as_of) - pd.Timedelta(days=self.config['data']['history_calendar_days'])
                if frame.empty or frame.index[0] > floor + pd.Timedelta(days=7):
                    continue
                if (pd.Timestamp(self.as_of) - frame.index[-1]).days > 30:
                    continue
                refreshed = meta.get('last_full_as_of', meta['as_of'])
                if (pd.Timestamp(self.as_of) - pd.Timestamp(refreshed)).days >= 30:
                    continue
                if 'Stock Splits' not in frame or frame.index.has_duplicates:
                    continue
                self.seed_refresh_dates[ticker] = refreshed
                return frame
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None

    def fetch(self, tickers):
        for quote in super().fetch(tickers):
            if quote.price_success and quote.source != 'cache':
                # Periodic full refresh catches revisions outside the overlap.
                quote.metadata['last_full_as_of'] = self.as_of if quote.ticker in self.full_refresh else self.seed_refresh_dates.get(quote.ticker, self.as_of)
                from pullback_data import write_json
                write_json(self._paths(quote.ticker)[1], quote.metadata)
            yield quote

    def _download(self, **kwargs):
        tickers = kwargs['tickers']
        seeds = {t: self.seed(t) for t in tickers}
        full = [t for t in tickers if seeds[t] is None]
        delta = [t for t in tickers if seeds[t] is not None]
        result = {}
        for batch, incremental in [(full, False), (delta, True)]:
            if not batch:
                continue
            start = kwargs['start']
            if incremental:
                start = (min(seeds[t].index[-1] for t in batch) - pd.Timedelta(days=10)).date().isoformat()
            downloaded = self.provider(**{**kwargs, 'tickers': batch, 'start': start})
            fallback = []
            for ticker in batch:
                frame = extract_ticker_frame(downloaded, ticker, len(batch))
                if frame.empty or 'Close' not in frame or not frame.Close.notna().any():
                    continue
                frame = frame.dropna(how='all').copy()
                frame.index = pd.DatetimeIndex(frame.index).tz_localize(None).normalize()
                if incremental:
                    try:
                        frame = merge_window(seeds[ticker], frame, kwargs['start'])
                        self.stats['incremental'] += 1
                    except ValueError:
                        fallback.append(ticker)
                        continue
                else:
                    self.stats['full'] += 1
                    self.full_refresh.add(ticker)
                result[ticker] = frame
            if fallback:
                refreshed = self.provider(**{**kwargs, 'tickers': fallback})
                for ticker in fallback:
                    frame = extract_ticker_frame(refreshed, ticker, len(fallback))
                    if not frame.empty:
                        result[ticker] = frame
                        self.stats['full_fallback'] += 1
                        self.full_refresh.add(ticker)
        return pd.concat(result, axis=1) if result else pd.DataFrame()
