"""Weekly chart data must describe the same snapshot as the unchanged detector."""
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import os

import pandas as pd

from app import render_html, run_scan
from screener import analyse_ticker
from test_weekly_regression import weekly_fixture
from weekly_charts import add_charts, prepare_chart


def ohlcv():
    data = weekly_fixture()
    data['Open'] = data.Close * .995
    data['High'] = data.Close * 1.02
    data['Low'] = data.Close * .98
    return data


def chart_data(source):
    return json.loads(re.search(r'id="weekly-chart-data">(.*?)</script>', source, re.S)[1])


class WeeklyChartTests(unittest.TestCase):
    def setUp(self):
        self.frame = ohlcv()
        self.row = {**analyse_ticker('TEST', self.frame), 'Name': 'Example', 'Exchange': 'NASDAQ'}
        self.chart = prepare_chart(self.frame, self.row['LastDate'], self.row['Price'])

    def page(self, rows=None, charts=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'weekly.html'
            render_html(pd.DataFrame(rows or [self.row]), path, len(rows or [self.row]), charts=charts)
            return path.read_text(encoding='utf-8')

    def test_original_week_dates_ohlcv_and_warm_moving_averages(self):
        self.assertEqual(len(self.chart['bars']), 104)
        first, last = self.chart['bars'][0], self.chart['bars'][-1]
        self.assertEqual(last['date'], self.row['LastDate'])
        self.assertAlmostEqual(last['close'], self.row['Price'], places=2)
        self.assertAlmostEqual(first['open'], self.frame.Open.iloc[-104], places=5)
        self.assertAlmostEqual(first['sma40'], self.frame.Close.rolling(40).mean().iloc[-104], places=5)
        self.assertAlmostEqual(last['sma10'], self.frame.Close.tail(10).mean(), places=5)

    def test_future_bars_are_excluded_and_detector_input_is_unchanged(self):
        original = self.frame.copy(deep=True)
        signal = self.frame.iloc[-8]
        date = self.frame.index[-8].date().isoformat()
        changed = self.frame.copy()
        changed.iloc[-7:, changed.columns.get_loc('High')] = 99999
        chart = prepare_chart(changed, date, round(signal.Close, 2))
        self.assertEqual(chart, prepare_chart(self.frame.iloc[:-7], date, round(signal.Close, 2)))
        pd.testing.assert_frame_equal(self.frame, original)
        self.assertEqual(analyse_ticker('TEST', self.frame)['Score'], 88.3)

    def test_snapshot_date_and_price_mismatches_do_not_show_a_chart(self):
        self.assertIsNone(prepare_chart(self.frame, '2099-01-01', self.row['Price']))
        self.assertIsNone(prepare_chart(self.frame, self.row['LastDate'], self.row['Price'] + 1))
        self.assertIsNone(prepare_chart(self.frame, self.row['LastDate'], float('nan')))
        page = add_charts(self.page(), {'TEST': {**self.chart, 'as_of': '2099-01-01'}})
        self.assertEqual(chart_data(page), {})
        self.assertIn('チャートデータなし', page)

    def test_incomplete_or_invalid_ohlcv_is_not_fabricated(self):
        self.assertIsNone(prepare_chart(self.frame.drop(columns='Open'), self.row['LastDate'], self.row['Price']))
        for field, value in [('High', 1), ('Low', float('inf')), ('Volume', -1), ('Open', float('nan'))]:
            with self.subTest(field=field):
                broken = self.frame.copy()
                broken.iloc[-20, broken.columns.get_loc(field)] = value
                self.assertIsNone(prepare_chart(broken, self.row['LastDate'], self.row['Price']))

    def test_missing_warmup_and_timezone_do_not_shift_week_labels(self):
        data = self.frame.tail(20).copy()
        data.index = data.index.tz_localize('America/New_York')
        chart = prepare_chart(data, self.row['LastDate'], self.row['Price'])
        self.assertEqual(chart['bars'][-1]['date'], self.row['LastDate'])
        self.assertIsNone(chart['bars'][-1]['sma40'])
        self.assertIsNone(chart['bars'][0]['sma10'])
        self.assertIsNotNone(chart['bars'][-1]['sma10'])

    def test_pre_listing_padding_is_trimmed_but_internal_gaps_are_rejected(self):
        data = self.frame.copy()
        data.iloc[:-85] = float('nan')
        chart = prepare_chart(data, self.row['LastDate'], self.row['Price'])
        self.assertEqual(len(chart['bars']), 85)
        self.assertEqual(chart['bars'][0]['date'], self.frame.index[-85].date().isoformat())
        data.iloc[-50] = float('nan')
        self.assertIsNone(prepare_chart(data, self.row['LastDate'], self.row['Price']))

    def test_add_charts_preserves_every_card_and_is_idempotent(self):
        rows = [{**self.row, 'Ticker': f'TEST{i}'} for i in range(21)]
        charts = {row['Ticker']: self.chart for row in rows}
        before = self.page(rows)
        after = add_charts(before, charts)
        self.assertEqual(len(chart_data(after)), 21)
        self.assertEqual(after.count('data-bottom-weeks="17" hidden>'), 1)
        self.assertEqual(after.count('data-weekly-expand='), 21)
        self.assertEqual(add_charts(after, charts), after)
        stripped = re.sub(r'<!-- weekly-charts:(?:style|runtime):start -->.*?<!-- weekly-charts:(?:style|runtime):end -->', '', after, flags=re.S)
        stripped = re.sub(r'<!-- weekly-chart:start -->.*?<!-- weekly-chart:end -->', '', stripped, flags=re.S)
        self.assertEqual(stripped, before)

    def test_json_cannot_end_the_script_element(self):
        ticker = 'TEST</script><script>alert(1)</script>'
        page = self.page([{**self.row, 'Ticker': ticker}], {ticker: self.chart})
        self.assertEqual(list(chart_data(page)), [ticker])
        self.assertNotIn('TEST</script>', page)
        self.assertIn('TEST\\u003c/script>', page)

    def test_full_scan_reuses_one_download_and_does_not_change_scores(self):
        universe = pd.DataFrame([{'Ticker': 'TEST', 'Name': 'Example', 'Exchange': 'NASDAQ'}])
        old_cwd = Path.cwd()
        # Chart assets are resolved from the module, not the invocation directory.
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.chdir(tmp)
                with patch('app.fetch_us_equity_universe', return_value=universe), \
                     patch('app.download_batch', return_value=self.frame) as download, \
                     patch('app.fetch_snapshot', return_value={}), \
                     patch('app.add_market_caps', side_effect=lambda result, snapshot: result), \
                     patch('app.time.sleep'):
                    result = run_scan('full', False, now=self.frame.index[-1].tz_localize('UTC') + pd.Timedelta(days=2))
                expected_end = (self.frame.index[-1].to_period('W-SUN').end_time + pd.Timedelta(days=1)).date().isoformat()
                download.assert_called_once_with(['TEST'], end=expected_end)
                self.assertEqual(result.iloc[0]['Score'], 88.3)
                saved = pd.read_csv('output/results.csv')
                self.assertEqual(saved.iloc[0]['Price'], self.row['Price'])
                self.assertNotIn('chart', saved.columns)
                self.assertEqual(chart_data(Path('output/results.html').read_text(encoding='utf-8')), {'TEST': self.chart})
            finally:
                os.chdir(old_cwd)


if __name__ == '__main__':
    unittest.main()
