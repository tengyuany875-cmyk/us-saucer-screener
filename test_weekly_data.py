"""Weekly update failures must not become a public empty or unfinished week."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from app import run_scan
import history_update
from publish_site import weekly
from test_weekly_regression import weekly_fixture
from screener import analyse_ticker
from weekly_data import completed_week, prepare_weekly, quality_report, save_report, validate_report


@contextmanager
def workspace():
    previous = Path.cwd()
    with tempfile.TemporaryDirectory() as temp:
        try:
            os.chdir(temp)
            yield Path(temp)
        finally:
            os.chdir(previous)


class WeeklyDataTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 8, 10, tzinfo=timezone.utc)
        self.week = {'week_start': '2026-11-30', 'week_end': '2026-12-04'}
        self.frame = weekly_fixture()
        self.frame.index = pd.date_range(end='2026-12-04', periods=len(self.frame), freq='W-FRI')
        self.universe = pd.DataFrame([{'Ticker': 'TEST', 'Name': 'Example', 'Exchange': 'NASDAQ'}])

    def test_week_closes_only_after_final_session_and_delay(self):
        self.assertEqual(completed_week(self.now), self.week)
        before = datetime(2026, 12, 4, 21, 29, tzinfo=timezone.utc)
        self.assertEqual(completed_week(before)['week_start'], '2026-11-23')
        self.assertEqual(completed_week(before.replace(minute=30)), self.week)
        with self.assertRaises(ValueError): completed_week(datetime(2026, 12, 8))

    def test_exchange_holidays_half_days_and_dst(self):
        self.assertEqual(completed_week(datetime(2026, 11, 27, 18, 30, tzinfo=timezone.utc)),
                         {'week_start': '2026-11-23', 'week_end': '2026-11-27'})
        self.assertEqual(completed_week(datetime(2026, 4, 2, 20, 30, tzinfo=timezone.utc)),
                         {'week_start': '2026-03-30', 'week_end': '2026-04-02'})
        self.assertEqual(completed_week(datetime(2026, 6, 12, 20, 30, tzinfo=timezone.utc))['week_end'], '2026-06-12')

    def test_current_partial_week_is_removed_without_mutating_source(self):
        future = self.frame.tail(1).copy()
        future.index = pd.DatetimeIndex(['2026-12-07'])
        future['Close'] = 99999
        raw = pd.concat([self.frame, future])
        prepared, status = prepare_weekly(raw, self.week, 80)
        self.assertEqual(status, 'ok')
        pd.testing.assert_frame_equal(prepared, self.frame, check_freq=False)
        self.assertEqual(raw.Close.iloc[-1], 99999)

    def test_empty_stale_invalid_and_new_listing_are_distinct(self):
        self.assertEqual(prepare_weekly(pd.DataFrame(), self.week, 80)[1], 'fetch_failed')
        self.assertEqual(prepare_weekly(self.frame.iloc[:-1], self.week, 80)[1], 'stale')
        broken = self.frame.copy(); broken.iloc[-1, 0] = float('nan')
        self.assertEqual(prepare_weekly(broken, self.week, 80)[1], 'invalid_data')
        short = self.frame.tail(4)
        self.assertEqual(prepare_weekly(short, self.week, 80)[1], 'insufficient_history')
        padded = self.frame.copy(); padded.iloc[:-4] = float('nan')
        self.assertEqual(prepare_weekly(padded, self.week, 80)[1], 'insufficient_history')

    def test_quality_threshold_includes_valid_short_history_and_rejects_analysis_errors(self):
        rows = [{'DataStatus': 'ok'}] * 94 + [{'DataStatus': 'insufficient_history'}] + [{'DataStatus': 'fetch_failed'}] * 5
        report = quality_report(rows, self.week, 'full', 0, self.now)
        self.assertTrue(report['quality_passed'])
        validate_report(report, self.now)
        self.assertFalse(quality_report(rows[:-6] + [{'DataStatus': 'fetch_failed'}] * 6, self.week, 'full', 0)['quality_passed'])
        self.assertFalse(quality_report([{'DataStatus': 'ok'}] * 99 + [{'DataStatus': 'analysis_error'}], self.week, 'full', 0)['quality_passed'])

    def test_batch_alignment_empty_rows_are_removed_but_missing_weeks_are_rejected(self):
        padding = pd.DataFrame(float('nan'), index=self.frame.index[-5:] - pd.Timedelta(days=2), columns=self.frame.columns)
        padded = pd.concat([self.frame, padding]).sort_index()
        data, status = prepare_weekly(padded, self.week, 80)
        self.assertEqual(status, 'ok')
        pd.testing.assert_frame_equal(data, self.frame, check_freq=False)
        missing_week = self.frame.drop(self.frame.index[-10])
        self.assertEqual(prepare_weekly(missing_week, self.week, 80)[1], 'invalid_data')

    def scan(self, frame):
        with patch('app.fetch_us_equity_universe', return_value=self.universe), \
             patch('app.download_batch', return_value=frame), patch('app.time.sleep'), \
             patch('app.fetch_snapshot', return_value={}), \
             patch('app.add_market_caps', side_effect=lambda result, snapshot: result):
            return run_scan('full', False, now=self.now)

    def test_failed_acquisition_leaves_previous_results_and_records_failure(self):
        with workspace() as root:
            (root/'output').mkdir()
            for name in ['results.csv', 'results.html']: (root/'output'/name).write_text('previous good result')
            with self.assertRaises(RuntimeError): self.scan(pd.DataFrame())
            self.assertEqual((root/'output/results.html').read_text(), 'previous good result')
            self.assertEqual((root/'output/results.csv').read_text(), 'previous good result')
            report = json.loads((root/'output/weekly_status.json').read_text())
            self.assertFalse(report['quality_passed'])
            self.assertEqual(report['status_counts'], {'fetch_failed': 1})

    def test_zero_candidates_are_valid_and_history_and_publication_still_work(self):
        flat = self.frame.copy(); flat.Close = 50.
        with workspace() as root:
            results = self.scan(flat)
            self.assertTrue(results.empty)
            self.assertIn('Ticker', pd.read_csv('output/results.csv').columns)
            (root/'history').mkdir(); (root/'docs').mkdir()
            self.universe.to_csv('history/candidates.csv', index=False)
            pd.DataFrame(columns=['MarketDate', 'Ticker']).to_csv('history/weekly_tracking.csv', index=False)
            with patch('weekly_data.completed_week', return_value=self.week), \
                 patch('history_update.fetch_latest_weekly_prices', return_value={}):
                history_update.main()
            tracking = pd.read_csv('history/weekly_tracking.csv')
            self.assertEqual(tracking.MarketDate.tolist(), ['2026-11-30'])
            self.assertEqual(tracking.InScreener.tolist(), [False])
            content = weekly(root, root/'output/results.html', require_quality=True, now=self.now)
            self.assertIn('条件に合う候補はありませんでした', content)
            self.assertIn('対象週 2026-11-30 〜 2026-12-04', content)
            self.assertTrue((root/'docs/weekly-status.json').exists())

    def test_partial_stale_and_bad_quality_cannot_overwrite_public_page(self):
        for changes in [{'scope': 'quick'}, {'week_start': '2026-11-23'}, {'quality_passed': False},
                        {'price_success_count': 0}]:
            with self.subTest(changes=changes), workspace() as root:
                (root/'output').mkdir(); (root/'docs').mkdir()
                (root/'docs/index.html').write_text('previous good page')
                report = quality_report([{'DataStatus': 'ok'}], self.week, 'full', 0, self.now)
                save_report(root/'output/weekly_status.json', {**report, **changes})
                with self.assertRaises(ValueError): weekly(root, root/'output/results.html', require_quality=True, now=self.now)
                self.assertEqual((root/'docs/index.html').read_text(), 'previous good page')

    def test_tracking_uses_same_completed_week_even_for_holiday_labels(self):
        data = self.frame.tail(2).copy()
        data.index = pd.DatetimeIndex(['2026-11-24', '2026-11-30'])
        with patch('history_update.yf.download', return_value=data), patch('history_update.time.sleep'):
            result = history_update.fetch_latest_weekly_prices(['TEST'], '2026-11-23')
        self.assertEqual(result['TEST']['DataDate'], '2026-11-24')

    def test_different_bar_labels_in_one_week_share_one_history_key(self):
        row = {**analyse_ticker('TEST', self.frame), 'Exchange': 'NASDAQ'}
        results = pd.DataFrame([{**row,'Ticker':'A','LastDate':'2026-11-30'},
                                {**row,'Ticker':'B','LastDate':'2026-12-02'}])
        with workspace() as root:
            (root/'history').mkdir()
            results.to_csv('history/candidates.csv', index=False)
            pd.DataFrame(columns=['MarketDate','Ticker']).to_csv('history/weekly_tracking.csv', index=False)
            with patch('history_update.fetch_latest_weekly_prices', return_value={}):
                history_update.update_weekly_tracking(results)
                history_update.update_weekly_tracking(results)
            tracking = pd.read_csv('history/weekly_tracking.csv')
            self.assertEqual(tracking.MarketDate.tolist(), ['2026-11-30']*2)
            self.assertEqual(results.LastDate.tolist(), ['2026-11-30','2026-12-02'])


if __name__ == '__main__': unittest.main()
