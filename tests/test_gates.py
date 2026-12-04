"""Session gates that must stay closed without a PLC or a NIC."""

from __future__ import annotations

import unittest

from ethercat_check.ads_bus import AdsBus, AdsError
from ethercat_check.direct_bus import DirectBus, DirectError


class GateTests(unittest.TestCase):
    def test_ads_write_stays_closed_until_connected(self) -> None:
        bus = AdsBus()
        with self.assertRaises(AdsError):
            bus.write(0, "Term 1 (EL2008).Channel 1.Output", True)
        self.assertFalse(bus.status()["writes_open"])

    def test_direct_outputs_stay_closed(self) -> None:
        bus = DirectBus()
        with self.assertRaises(DirectError):
            bus.start()
        with self.assertRaises(DirectError):
            bus.set_armed(True)
        with self.assertRaises(DirectError):
            bus.write(0, "out-bool-0", True)
        self.assertFalse(bus.status()["writes_open"])
        self.assertEqual(bus.rows(), [])


if __name__ == "__main__":
    unittest.main()
