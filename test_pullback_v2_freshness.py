import unittest
from pathlib import Path
import tempfile
import re
from pullback_v2.core import load_config
from pullback_v2.freshness import with_calendar
from pullback_v2.publishing import copy_assets


class FreshnessCalendarTests(unittest.TestCase):
    def test_holiday_half_day_and_weekend_close_times_are_exchange_based(self):
        original={'snapshots':[{'date':'2026-11-25'}],'default':'snapshots/live-2026-11-25.json'}
        result=with_calendar(original,load_config())
        self.assertNotIn('market_sessions',original)
        rows={row['date']:row['available_at_utc'] for row in result['market_sessions']}
        self.assertNotIn('2026-11-26',rows)
        self.assertNotIn('2026-11-28',rows)
        self.assertNotIn('2026-11-29',rows)
        self.assertEqual(rows['2026-11-25'],'2026-11-25T21:30:00+00:00')
        self.assertEqual(rows['2026-11-27'],'2026-11-27T18:30:00+00:00')
        self.assertEqual(rows['2026-11-30'],'2026-11-30T21:30:00+00:00')
        self.assertEqual(len(rows),91)

    def test_old_retained_dates_do_not_shorten_the_latest_calendar(self):
        result=with_calendar({'snapshots':[{'date':'2026-12-02'},{'date':'2026-11-25'}]},load_config())
        self.assertEqual(result['market_sessions'][0]['date'],'2026-12-02')
        self.assertEqual(set(result['market_sessions'][0]),{'date','available_at_utc'})

    def test_recovery_assets_are_versioned_without_changing_project_relative_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);copy_assets(root);page=(root/'index.html').read_text(encoding='utf-8')
            for asset in ['ui.js','freshness.js','reviews.js','ui.css']:
                self.assertRegex(page,re.escape(asset)+r'\?v=[a-f0-9]{12}')
                self.assertTrue((root/asset).exists())
            copy_assets(root)
            self.assertEqual((root/'index.html').read_text(encoding='utf-8'),page)


if __name__=='__main__': unittest.main()
