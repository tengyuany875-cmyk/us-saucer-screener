"""Publish exchange close times so a stopped scheduler cannot hide stale data."""
import pandas as pd
from pullback_data import Sessions


def with_calendar(index, config):
    """Calendar metadata only: contains no future prices or detection inputs."""
    day = max(row['date'] for row in index['snapshots'])
    sessions = Sessions()
    days = [pd.Timestamp(day), *sessions.following(day, 90)]
    delay = pd.Timedelta(minutes=config['data']['close_delay_minutes'])
    calendar = [dict(date=date.date().isoformat(),
                     available_at_utc=(sessions.calendar.session_close(date) + delay).isoformat()) for date in days]
    return {**index, 'market_sessions': calendar}
