"""Parser checks for EtherCAT identity, status, and channel layout."""

from __future__ import annotations

import unittest

from ethercat_check.decode import (
    assign_symbols,
    channel_hint,
    classify,
    decode_identity,
    decode_status,
    get_bit,
    get_int16,
    layout_process,
    parse_io_symbol,
    set_bit,
    set_int16,
    terminal_allows_output,
)


def _identity(product_code: int, coe_name: str = ""):
    return decode_identity(2, product_code, 0, 1, coe_name)


class IdentityTests(unittest.TestCase):
    def test_el1008_from_product_code(self) -> None:
        identity = _identity(0x03F03052)
        self.assertEqual(identity.type_name, "EL1008")
        self.assertEqual(identity.family, "EL")
        self.assertEqual(identity.number, 1008)

    def test_ek1100_from_product_code(self) -> None:
        identity = _identity(0x044C2C52)
        self.assertEqual(identity.type_name, "EK1100")
        self.assertEqual(identity.family, "EK")

    def test_other_vendor_stays_hex(self) -> None:
        identity = decode_identity(0x1A, 0xABC, 1, 2)
        self.assertEqual(identity.type_name, "0x0000001A/0x00000ABC")
        self.assertIsNone(identity.family)
        self.assertEqual(classify(identity.family, identity.number, identity.type_name), "other")

    def test_coe_name_overrides_family(self) -> None:
        identity = _identity(0x03F03052, "EP1008-0000")
        self.assertEqual(identity.type_name, "EP1008")
        self.assertEqual(identity.family, "EP")
        self.assertEqual(identity.display_name, "EP1008-0000")

    def test_ax_name_is_a_drive(self) -> None:
        identity = decode_identity(2, 0x1234, 0, 0, "AX5206-0000")
        self.assertEqual(identity.type_name, "AX5206")
        self.assertEqual(classify(identity.family, identity.number, identity.type_name), "drive")


class StatusTests(unittest.TestCase):
    def test_operational(self) -> None:
        status = decode_status(0x08, 0x00)
        self.assertEqual(status.state, "OP")
        self.assertTrue(status.in_op)
        self.assertTrue(status.link_ok)
        self.assertEqual(status.link, "ok")
        self.assertFalse(status.marked)

    def test_error_bit_is_not_healthy_op(self) -> None:
        status = decode_status(0x18, 0x00)
        self.assertEqual(status.state, "OP")
        self.assertTrue(status.error)
        self.assertFalse(status.in_op)
        self.assertTrue(status.marked)

    def test_link_missing_at_port_b(self) -> None:
        status = decode_status(0x08, 0x24)
        self.assertEqual(status.link, "link missing at port B")
        self.assertFalse(status.link_ok)
        self.assertTrue(status.marked)

    def test_preop(self) -> None:
        status = decode_status(0x02, 0x00)
        self.assertEqual(status.state, "PREOP")
        self.assertFalse(status.in_op)


class LayoutTests(unittest.TestCase):
    def test_el1008_eight_input_bits(self) -> None:
        identity = _identity(0x03F03052)
        layout = layout_process(identity, bytes([0b0000_0101]), b"")
        self.assertEqual(layout.io_class, "digital_in")
        self.assertEqual(len(layout.channels), 8)
        self.assertTrue(get_bit(bytes([0b0000_0101]), 0))
        self.assertFalse(get_bit(bytes([0b0000_0101]), 1))
        self.assertTrue(all(not channel.writable for channel in layout.channels))
        self.assertEqual(layout.raw, [])

    def test_extra_input_bytes_are_raw(self) -> None:
        identity = _identity(0x03F03052)
        layout = layout_process(identity, bytes([0xFF, 0x11, 0x22]), b"")
        self.assertEqual(len(layout.channels), 8)
        self.assertEqual(layout.raw[0].hex, "1122")
        self.assertTrue(all(not channel.writable for channel in layout.channels))

    def test_el2008_outputs_are_writable(self) -> None:
        identity = _identity(0x07D83052)
        self.assertEqual(identity.type_name, "EL2008")
        layout = layout_process(identity, b"", bytes([0]))
        self.assertEqual(layout.io_class, "digital_out")
        self.assertEqual(len(layout.channels), 8)
        self.assertTrue(all(channel.writable for channel in layout.channels))
        self.assertTrue(terminal_allows_output(identity, "bool"))
        self.assertFalse(terminal_allows_output(identity, "int16"))

    def test_safety_and_drive_are_refused(self) -> None:
        safety = _identity(0x07703052)
        drive = _identity(0x1C213052)
        self.assertEqual(safety.type_name, "EL1904")
        self.assertEqual(drive.type_name, "EL7201")
        for identity in (safety, drive):
            layout = layout_process(identity, bytes(8), bytes(8))
            self.assertEqual(layout.channels, [])
            self.assertFalse(terminal_allows_output(identity, "bool"))
            self.assertFalse(terminal_allows_output(identity, "int16"))
            self.assertTrue(layout.raw)

    def test_analog_words_and_clamp(self) -> None:
        identity = _identity(0x0FA43052)
        self.assertEqual(identity.type_name, "EL4004")
        image = bytearray(b"\x00\x00\x00\x00\x00\x00\x00\x00\xAB")
        layout = layout_process(identity, b"", bytes(image))
        self.assertEqual(layout.io_class, "analog_out")
        self.assertEqual(len(layout.channels), 4)
        self.assertEqual(layout.channels[0].kind, "int16")
        self.assertTrue(all(channel.writable for channel in layout.channels))
        self.assertEqual(layout.raw[0].hex, "ab")
        set_int16(image, 0, 40000)
        self.assertEqual(get_int16(image, 0), 32767)
        set_int16(image, 1, -40000)
        self.assertEqual(get_int16(image, 1), -32768)

    def test_analog_input_with_status_tail(self) -> None:
        identity = _identity(0x0BF63052)
        self.assertEqual(identity.type_name, "EL3062")
        layout = layout_process(identity, b"\x01\x00\x02\x00\x0A\x0B", b"")
        self.assertEqual(len(layout.channels), 2)
        self.assertFalse(any(channel.writable for channel in layout.channels))
        self.assertEqual(layout.raw[0].hex, "0a0b")

    def test_unknown_large_pdo_stays_raw(self) -> None:
        self.assertIsNone(channel_hint(1259))
        identity = _identity(0x04EB3052, "EL1259")
        layout = layout_process(identity, bytes(32), bytes(16))
        self.assertEqual(layout.channels, [])
        self.assertEqual(len(layout.raw), 2)

    def test_bit_packing_is_little_endian(self) -> None:
        data = bytearray(2)
        set_bit(data, 0, True)
        set_bit(data, 8, True)
        self.assertEqual(data[0], 0x01)
        self.assertEqual(data[1], 0x01)
        set_bit(data, 0, False)
        self.assertFalse(get_bit(data, 0))
        self.assertTrue(get_bit(data, 8))

    def test_coupler_has_no_channels(self) -> None:
        identity = _identity(0x044C2C52)
        layout = layout_process(identity, b"", b"")
        self.assertEqual(layout.channels, [])
        self.assertEqual(layout.raw, [])


class SymbolTests(unittest.TestCase):
    def test_last_term_wins(self) -> None:
        parsed = parse_io_symbol(
            "TIID^Device 1 (EtherCAT)^Term 12 (EK1100)^Term 13 (EL1008)^Channel 1^Input"
        )
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.term, 13)
        self.assertEqual(parsed.type_name, "EL1008")
        self.assertEqual(parsed.direction, "input")
        self.assertEqual(parsed.label, "Channel 1")

    def test_underscore_channel_name(self) -> None:
        parsed = parse_io_symbol("Term 13 (EL1008).SM_0.Channel_1_Input")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed.direction, "input")
        self.assertEqual(parsed.label, "SM_0.Channel_1")

    def test_plc_symbol_is_ignored(self) -> None:
        self.assertIsNone(parse_io_symbol("MAIN.bStart"))

    def test_two_terminals_zip_in_term_order(self) -> None:
        slaves = [(4, "EL1008"), (2, "EL1008"), (1, "EK1100")]
        symbols = [
            parse_io_symbol("Term 15 (EL1008).Channel 1.Input"),
            parse_io_symbol("Term 13 (EL1008).Channel 2.Input"),
        ]
        assert symbols[0] is not None and symbols[1] is not None
        assigned = assign_symbols(slaves, [symbols[0], symbols[1]])
        self.assertEqual(assigned[2][0].term, 13)
        self.assertEqual(assigned[4][0].term, 15)
        self.assertEqual(assigned[1], [])

    def test_ambiguous_counts_assign_nothing(self) -> None:
        slaves = [(1, "EL2008"), (2, "EL2008")]
        symbol = parse_io_symbol("Term 4 (EL2008).Channel 1.Output")
        assert symbol is not None
        assigned = assign_symbols(slaves, [symbol])
        self.assertEqual(assigned[1], [])
        self.assertEqual(assigned[2], [])

    def test_single_slave_takes_symbols_without_a_term(self) -> None:
        symbol = parse_io_symbol("Inputs.EL1008.Channel 1.Input")
        assert symbol is not None
        self.assertIsNone(symbol.term)
        assigned = assign_symbols([(3, "EL1008")], [symbol])
        self.assertEqual(assigned[3], [symbol])


if __name__ == "__main__":
    unittest.main()
