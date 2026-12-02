"""Opt-in vendor-cache checks: python -m unittest -v integration_pullback_v2.

Missing fixtures intentionally FAIL this explicit integration command. They
are not silently skipped and are not required for clean-checkout unit tests.
"""
import unittest
import test_pullback_v2 as baseline
from pullback_data import Sessions
from pullback_backtest_engine import Series
from pullback_v2.core import load_config


class V2VendorDataTests(baseline.V2PriceSeriesTests):
    @classmethod
    def setUpClass(cls):
        from pullback_v2_backtest import raw
        cls.config=load_config(); cls.sessions=Sessions()
        cls.raw,_=raw('AAPL'); cls.spy_raw,_=raw('SPY')
        cls.stock=Series('AAPL',cls.raw,cls.sessions,cls.config)
        cls.spy=Series('SPY',cls.spy_raw,cls.sessions,cls.config)


if __name__=='__main__': unittest.main()
