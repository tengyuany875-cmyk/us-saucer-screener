"""Completed-week and acquisition checks, separate from pattern detection."""
from datetime import datetime, timezone
import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd


MINIMUM_SUCCESS_RATE = .95
RESULT_COLUMNS = ['Ticker', 'Score', 'Stage', 'Price', 'DrawdownToBottomPct',
                  'RecoveryPct', 'BottomWeeks', 'VolumeRatio4wVs12w', 'AverageDollarVolume',
                  'DistanceSMA10Pct', 'DistanceSMA40Pct', 'DistanceSMA200wPct',
                  'Distance52wHighPct', 'LastDate', 'Name', 'Exchange']


def completed_week(now=None):
    stamp = pd.Timestamp(now or datetime.now(timezone.utc))
    if stamp.tzinfo is None:
        raise ValueError('now must be timezone aware')
    local = stamp.tz_convert('America/New_York').tz_localize(None).normalize()
    monday = local - pd.Timedelta(days=local.weekday())
    calendar = xcals.get_calendar('XNYS')
    for _ in range(3):
        sessions = calendar.sessions_in_range(monday, monday + pd.Timedelta(days=6))
        if len(sessions) and stamp >= calendar.session_close(sessions[-1]) + pd.Timedelta(minutes=30):
            return {'week_start': monday.date().isoformat(),
                    'week_end': sessions[-1].date().isoformat()}
        monday -= pd.Timedelta(days=7)
    raise ValueError('No completed trading week in calendar')


def prepare_weekly(raw, week, minimum_history):
    if raw.empty or not {'Close', 'Volume'}.issubset(raw.columns):
        return pd.DataFrame(), 'fetch_failed'
    data = raw.copy()
    index = pd.DatetimeIndex(pd.to_datetime(data.index))
    data.index = index.tz_localize(None) if index.tz is not None else index
    data = data.loc[data.index < pd.Timestamp(week['week_start']) + pd.Timedelta(days=7)].sort_index()
    # Batch alignment adds entirely empty rows for other stocks' bar labels.
    # Removing those rows does not fill a price or create a candle.
    fields = [c for c in ['Open', 'High', 'Low', 'Close', 'Volume'] if c in data]
    data = data.dropna(how='all', subset=fields)
    # Leading NaNs arise when a batch contains stocks with different listing dates.
    data = data.loc[data['Close'].first_valid_index():] if data['Close'].first_valid_index() is not None else data.iloc[:0]
    if data.empty:
        return data, 'fetch_failed'
    expected = pd.Timestamp(week['week_start'])
    if data.index[-1].normalize() - pd.Timedelta(days=data.index[-1].weekday()) != expected:
        return data, 'stale'
    recent = data[['Close', 'Volume']].tail(minimum_history).apply(pd.to_numeric, errors='coerce')
    weeks = data.index.to_period('W-SUN')[-minimum_history:]
    if (data.index.has_duplicates or not np.isfinite(recent.to_numpy(dtype=float)).all()
            or not recent.Close.gt(0).all() or not recent.Volume.ge(0).all() or recent.Volume.iloc[-1] <= 0
            or not weeks.is_unique or (len(weeks) > 1 and not (np.diff(weeks.asi8) == 1).all())):
        return data, 'invalid_data'
    return data, 'ok' if len(data) >= minimum_history else 'insufficient_history'


def quality_report(rows, week, mode, candidates, now=None):
    successes = sum(row['DataStatus'] in {'ok', 'insufficient_history'} for row in rows)
    rate = successes / len(rows) if rows else 0
    return {'schema': 1, **week, 'scope': mode, 'target_count': len(rows),
            'price_success_count': successes, 'price_success_rate': rate,
            'minimum_success_rate': MINIMUM_SUCCESS_RATE, 'candidate_count': candidates,
            'status_counts': {key: sum(row['DataStatus'] == key for row in rows)
                              for key in sorted({row['DataStatus'] for row in rows})},
            'quality_passed': rate >= MINIMUM_SUCCESS_RATE and not any(row['DataStatus'] == 'analysis_error' for row in rows),
            'checked_at_utc': (now or datetime.now(timezone.utc)).isoformat()}


def save_report(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    temp.replace(path)


def validate_report(report, now=None):
    expected = completed_week(now)
    total, successes = report['target_count'], report['price_success_count']
    if (report['scope'] != 'full' or not report['quality_passed'] or total <= 0
            or not 0 <= successes <= total or successes / total < MINIMUM_SUCCESS_RATE
            or abs(report['price_success_rate'] - successes / total) > 1e-9
            or any(report[key] != value for key, value in expected.items())
            or sum(report['status_counts'].values()) != total
            or successes != sum(report['status_counts'].get(k, 0) for k in ['ok', 'insufficient_history'])
            or report['status_counts'].get('analysis_error', 0)):
        raise ValueError('Weekly publication requires current, full-universe, quality-passed data')
    return expected
