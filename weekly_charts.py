"""Display-only weekly charts built from the detector's adjusted price data."""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
import re

import pandas as pd


ASSETS = Path(__file__).resolve().parent
FIELDS = ["Open", "High", "Low", "Close", "Volume"]


def prepare_chart(history: pd.DataFrame, as_of: str, price: float) -> dict | None:
    """Keep the exact signal week/price; never silently chart a newer snapshot.

    Yahoo's 1wk labels are week-start dates, not the last trading day of a week.
    Use the original 1wk bars, rather than resampling daily prices. Both moving
    averages are calculated before trimming the display to two years.
    """
    if not set(FIELDS).issubset(history.columns) or history.empty:
        return None
    data = history[FIELDS].copy().sort_index()
    data = data[~data.index.duplicated(keep="last")]
    dates = pd.DatetimeIndex(data.index)
    if dates.tz is not None:
        dates = dates.tz_localize(None)
    data.index = dates.normalize()
    cutoff = pd.Timestamp(as_of).normalize()
    data = data.loc[data.index <= cutoff]
    if data.empty or data.index[-1] != cutoff:
        return None
    data = data.apply(pd.to_numeric, errors="coerce")
    # A multi-ticker download pads newly listed companies with leading NaNs.
    first = data.first_valid_index()
    if first is None:
        return None
    data = data.loc[first:]
    valid = data.apply(lambda column: column.map(math.isfinite)).all(axis=1)
    valid &= (data[["Open", "High", "Low", "Close"]] > 0).all(axis=1)
    valid &= data["Volume"] >= 0
    valid &= data["High"] >= data[["Open", "Low", "Close"]].max(axis=1)
    valid &= data["Low"] <= data[["Open", "High", "Close"]].min(axis=1)
    # A gap inside the displayed series must not become a fabricated candle.
    if not valid.tail(104).all():
        return None
    if not math.isfinite(float(price)) or abs(float(data["Close"].iloc[-1]) - float(price)) > 0.011:
        return None
    close = data["Close"].where(valid)
    data["sma10"] = close.rolling(10).mean()
    data["sma40"] = close.rolling(40).mean()
    bars = []
    for date, row in data.tail(104).iterrows():
        bar = {"date": date.date().isoformat()}
        for column in FIELDS + ["sma10", "sma40"]:
            value = float(row[column])
            bar[column.lower()] = round(value, 6) if math.isfinite(value) else None
        bars.append(bar)
    return {"as_of": cutoff.date().isoformat(), "bars": bars}


def add_charts(source: str, charts: dict[str, dict]) -> str:
    """Add self-contained assets to the existing weekly page, preserving cards.

    Also used once to upgrade an already published snapshot without rescanning
    the universe or changing its detection results and reference metadata.
    """
    source = re.sub(r'<!-- weekly-charts:(?:style|runtime):start -->.*?<!-- weekly-charts:(?:style|runtime):end -->',
                    '', source, flags=re.S)
    source = re.sub(r'<!-- weekly-chart:start -->.*?<!-- weekly-chart:end -->', '', source, flags=re.S)
    used = {}

    def insert(match):
        card = match.group()
        ticker = html.unescape(re.search(r'<h2\b[^>]*>(.*?)</h2>', card, re.S)[1])
        key = html.escape(ticker, quote=True)
        chart = charts.get(ticker)
        # The card itself is authoritative, including on an existing snapshot.
        date = re.search(r'<dt>(?:基準日|週足開始日)</dt><dd>([^<]+)</dd>', card)
        price = re.search(r'class="price".*?<strong>\$([\d,.]+)</strong>', card, re.S)
        bars = chart.get("bars", []) if chart else []
        aligned = (bars and date and price and chart.get("as_of") == date[1]
                   and bars[-1]["date"] == date[1]
                   and abs(bars[-1]["close"] - float(price[1].replace(',', ''))) <= 0.011)
        if aligned:
            used[ticker] = chart
            block = (f'<div class="weekly-chart" data-weekly-ticker="{key}">'
                     f'<div class="weekly-chart-frame"></div><div class="weekly-chart-caption">'
                     '<span>週足 · 1年</span><span class="weekly-ma10">10週線</span>'
                     '<span class="weekly-ma40">40週線</span>'
                     f'<button type="button" data-weekly-expand="{key}" aria-label="{key}の週足チャートを拡大">拡大</button>'
                     '</div></div>')
        else:
            block = '<p class="weekly-chart-unavailable">チャートデータなし</p>'
        block = '<!-- weekly-chart:start -->' + block + '<!-- weekly-chart:end -->'
        return card.replace('<p class="market-cap-line"', block + '<p class="market-cap-line"', 1)

    source = re.sub(r'<article class="candidate"(?=[\s>])[^>]*>.*?</article>', insert, source, flags=re.S)
    css = (ASSETS / 'weekly_chart.css').read_text(encoding='utf-8')
    script = (ASSETS / 'weekly_chart.js').read_text(encoding='utf-8')
    data = json.dumps(used, ensure_ascii=False, separators=(',', ':'), allow_nan=False).replace('<', '\\u003c')
    source = source.replace('</head>', f'<!-- weekly-charts:style:start --><style>{css}</style><!-- weekly-charts:style:end --></head>', 1)
    runtime = ('<!-- weekly-charts:runtime:start -->'
               '<dialog id="weekly-chart-dialog" aria-labelledby="weekly-chart-title">'
               '<div class="weekly-dialog-heading"><h2 id="weekly-chart-title"></h2>'
               '<button type="button" id="weekly-chart-close" aria-label="チャートを閉じる">閉じる</button></div>'
               '<div id="weekly-large-chart"></div><p class="weekly-dialog-note">週足 · 最大2年 / 10週線・40週線 / 出来高</p></dialog>'
               f'<script type="application/json" id="weekly-chart-data">{data}</script><script>{script}</script>'
               '<!-- weekly-charts:runtime:end -->')
    return source.replace('</body>', runtime + '</body>', 1)
