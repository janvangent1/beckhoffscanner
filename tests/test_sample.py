"""The sample preview changes memory only."""

from __future__ import annotations

import unittest

from ethercat_check.sample_view import SampleError, SampleView


class SampleViewTests(unittest.TestCase):
    def test_force_stays_in_memory(self) -> None:
        sample = SampleView()
        sample.start()
        rows = sample.rows()
        self.assertEqual([row["type"] for row in rows], ["EK1100", "EL1008", "EL2008", "EL3064", "EL4004", "EL1904"])
        digital_in = sample.channels(2)
        self.assertTrue(digital_in["channels"][0]["value"])
        self.assertFalse(digital_in["channels"][0]["enabled"])
        sample.write(3, "do1", True)
        self.assertTrue(sample.channels(3)["channels"][0]["value"])
        sample.write(5, "ao1", 40000)
        self.assertEqual(sample.channels(5)["channels"][0]["value"], 32767)

    def test_inputs_and_twinsafe_are_not_forced(self) -> None:
        sample = SampleView()
        sample.start()
        with self.assertRaises(SampleError):
            sample.write(2, "di1", False)
        with self.assertRaises(SampleError):
            sample.write(6, "safe1", False)
        sample.stop()
        self.assertEqual(sample.rows(), [])


if __name__ == "__main__":
    unittest.main()
