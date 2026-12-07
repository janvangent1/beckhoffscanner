"""Session gates that must stay closed without a PLC or a NIC."""

from __future__ import annotations

import unittest

from ethercat_check.ads_bus import AdsBus, AdsError
from ethercat_check.direct_bus import (
    DirectBus,
    DirectError,
    _cycle_note,
    _left_out_message,
    _state_is_safeop,
)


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


class SafeopSkipTests(unittest.TestCase):
    def test_a_slave_below_safeop_is_not_ready(self) -> None:
        self.assertTrue(_state_is_safeop(0x04, safeop=4, op=8, error=0x10))
        self.assertTrue(_state_is_safeop(0x08, safeop=4, op=8, error=0x10))
        self.assertFalse(_state_is_safeop(0x02, safeop=4, op=8, error=0x10))
        self.assertFalse(_state_is_safeop(0x14, safeop=4, op=8, error=0x10))

    def test_one_stuck_slave_does_not_sound_like_a_bus_failure(self) -> None:
        note = _left_out_message(["SR-EC1"])
        self.assertEqual(note, "SR-EC1 stayed below SAFEOP and is left out of the I/O check.")
        self.assertEqual(_cycle_note(3, 6, note), note)
        self.assertEqual(_cycle_note(3, 6, ""), "Working counter mismatch.")
        self.assertEqual(
            _left_out_message(["SR-EC1"], none_ready=True),
            "No module reached SAFEOP. SR-EC1 stayed below SAFEOP.",
        )


if __name__ == "__main__":
    unittest.main()
