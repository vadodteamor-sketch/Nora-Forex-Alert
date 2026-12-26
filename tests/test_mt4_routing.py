import os
import unittest
from unittest.mock import patch

import main


class MT4RoutingTests(unittest.TestCase):
    def test_default_allowlist_is_eurusd_only(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(main.mt4_allowed_symbols(), {"EURUSD"})
            self.assertTrue(main.mt4_symbol_allowed("EUR/USD"))
            self.assertTrue(main.mt4_symbol_allowed("EURUSD"))
            self.assertFalse(main.mt4_symbol_allowed("BTC/USD"))

    def test_explicit_allowlist_normalizes_symbols(self):
        with patch.dict(os.environ, {"MT4_ALLOWED_SYMBOLS": "EUR/USD, GBP/USD"}, clear=False):
            self.assertEqual(main.mt4_allowed_symbols(), {"EURUSD", "GBPUSD"})
            self.assertTrue(main.mt4_symbol_allowed("GBP/USD"))
            self.assertFalse(main.mt4_symbol_allowed("BTC/USD"))

    def test_execution_notification_distinguishes_order_from_signal_result(self):
        message = main.format_mt5_result_notification(
            "signal-123",
            {"symbol": "EUR/USD", "timeframe": "15min"},
            {"status": "executed", "details": "Demo order opened; ticket=42"},
        )
        self.assertIn("DEMO ORDER OPENED", message)
        self.assertIn("signal-123", message)
        self.assertIn("Demo account only", message)
        self.assertIn("not a profit/loss statement", message)

    def test_rejected_volume_is_not_reported_as_execution(self):
        message = main.format_mt5_result_notification(
            "signal-456",
            {"symbol": "EUR/USD", "timeframe": "15min"},
            {"status": "rejected", "details": "Risk cap below minimum lot"},
        )
        self.assertIn("ORDER REJECTED; NO TRADE", message)
        self.assertNotIn("DEMO ORDER OPENED", message)


if __name__ == "__main__":
    unittest.main()
