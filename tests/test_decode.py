"""Parser checks for EtherCAT identity, status, and channel layout."""

from __future__ import annotations

import unittest

from ethercat_check.modules import lookup
from ethercat_check.decode import (
    assign_symbols,
    attention_class,
    channel_hint,
    classify,
    MappedEntry,
    decode_identity,
    decode_status,
    describe_safety,
    fsoe_command_name,
    get_bit,
    iolink_port_status,
    get_int16,
    get_uint32,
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

    def test_scan_preop_is_not_painted_as_a_fault(self) -> None:
        status = decode_status(0x02, 0x00)
        self.assertEqual(attention_class(status, running=False), "")

    def test_io_check_still_warns_when_a_slave_stays_in_preop(self) -> None:
        status = decode_status(0x02, 0x00)
        self.assertEqual(attention_class(status, running=True), "warn")

    def test_a_real_error_stays_red(self) -> None:
        status = decode_status(0x12, 0x00)
        self.assertEqual(attention_class(status, running=False), "bad")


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

    def test_el6224_default_image_is_port_status(self) -> None:
        identity = _identity(0x18503052)
        self.assertEqual(identity.type_name, "EL6224")
        layout = layout_process(identity, bytes(6), b"")
        self.assertEqual(layout.io_class, "iolink")
        self.assertEqual(
            [channel.name for channel in layout.channels],
            ["Device event", "Communication lost", "Port 1", "Port 2", "Port 3", "Port 4"],
        )
        self.assertEqual(layout.raw, [])
        self.assertFalse(any(channel.writable for channel in layout.channels))
        self.assertEqual(iolink_port_status(0x00), "disabled")
        self.assertEqual(iolink_port_status(0x03), "IO-Link operate")
        self.assertEqual(iolink_port_status(0x0B), "IO-Link operate, process data invalid")
        self.assertEqual(iolink_port_status(0xA0), "disabled, no device")

    def test_el6224_device_data_stays_raw_after_the_status(self) -> None:
        identity = _identity(0x18503052)
        layout = layout_process(identity, bytes(6) + b"\x11\x22", b"")
        self.assertEqual(len(layout.channels), 6)
        self.assertEqual(layout.raw[0].hex, "1122")

    def test_el1918_session_frame_does_not_invent_inputs(self) -> None:
        identity = _identity(0x077E3052)
        self.assertEqual(identity.type_name, "EL1918")
        frame = bytes.fromhex("4e99ad120000000000000117")
        views, note = describe_safety(identity, [], frame, bytes(8))
        self.assertEqual(fsoe_command_name(0x4E), "Session")
        shown = {view.name: view.value for view in views}
        self.assertEqual(shown["FSoE command"], "Session")
        self.assertEqual(shown["Connection ID"], "5889")
        self.assertIn("not valid", shown["Safe inputs"])
        self.assertEqual(shown["Error acknowledge"], "idle")
        self.assertNotIn("Input 1", shown)
        self.assertIn("Session", note)

    def test_el1918_process_data_splits_inputs_and_faults(self) -> None:
        identity = _identity(0x077E3052)
        entries = [
            MappedEntry("input", 0x6000, 1, 8, 0),
            MappedEntry("input", 0x6001, 1, 8, 8),
            MappedEntry("input", 0x6001, 2, 8, 16),
            MappedEntry("input", 0x6000, 3, 16, 24),
            MappedEntry("input", 0x6000, 2, 16, 40),
        ]
        image = bytes(12)
        image = bytearray(image)
        image[0] = 0x36
        image[1] = 0x01
        views, note = describe_safety(identity, entries, bytes(image), b"")
        shown = {view.name: view.value for view in views}
        self.assertEqual(shown["FSoE command"], "Process data")
        self.assertIs(shown["Input 1"], True)
        self.assertIs(shown["Input 1 fault"], False)
        self.assertIs(shown["Input 5"], False)
        self.assertNotIn("CRC", shown)
        self.assertIn("fault lamp", note)

    def test_short_iolink_image_stays_raw(self) -> None:
        identity = _identity(0x18503052)
        layout = layout_process(identity, bytes(4), b"")
        self.assertEqual(layout.channels, [])
        self.assertEqual(layout.raw[0].hex, "00000000")

    def test_unknown_large_pdo_stays_raw(self) -> None:
        self.assertEqual(channel_hint(1259), 16)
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

    def test_ep2308_is_four_inputs_and_four_outputs(self) -> None:
        identity = _identity(0x09044052, "EP2308-0001")
        self.assertEqual(identity.type_name, "EP2308")
        self.assertEqual(identity.display_name, "EP2308-0001")
        layout = layout_process(identity, bytes([0b0000_0101]), bytes([0b0001_0000]))
        self.assertEqual(layout.io_class, "digital_both")
        inputs = [channel for channel in layout.channels if channel.direction == "input"]
        outputs = [channel for channel in layout.channels if channel.direction == "output"]
        self.assertEqual(
            [channel.name for channel in inputs],
            ["Input 1 · connector 0", "Input 2 · connector 1", "Input 3 · connector 2", "Input 4 · connector 3"],
        )
        self.assertEqual(
            [channel.name for channel in outputs],
            ["Output 5 · connector 4", "Output 6 · connector 5", "Output 7 · connector 6", "Output 8 · connector 7"],
        )
        self.assertEqual([channel.index for channel in outputs], [4, 5, 6, 7])
        self.assertTrue(all(not channel.writable for channel in inputs))
        self.assertTrue(all(channel.writable for channel in outputs))
        self.assertEqual(layout.raw, [])
        self.assertTrue(get_bit(bytes([0b0000_0101]), 0))
        self.assertTrue(terminal_allows_output(identity, "bool"))

    def test_other_combis_pack_outputs_from_bit_zero(self) -> None:
        cases = (
            (_identity(0x07162C52, "EK1814"), ["Output 5", "Output 6", "Output 7", "Output 8"], [0, 1, 2, 3]),
            (_identity(0x071A2C52, "EK1818"), ["Output 9", "Output 10", "Output 11", "Output 12"], [0, 1, 2, 3]),
            (_identity(0x07242C52, "EK1828"), [f"Output {number}" for number in range(5, 13)], list(range(8))),
            (_identity(0x090C4052, "EP2316"), [f"Output {number}" for number in range(9, 17)], list(range(8))),
            (_identity(0x09224052, "EP2338"), [f"Output {number}" for number in range(9, 17)], list(range(8))),
            (_identity(0x09234052, "EP2339"), [f"Output {number} · connector {number}" for number in range(16)], list(range(16))),
        )
        for identity, names, indexes in cases:
            layout = layout_process(identity, bytes(4), bytes(4))
            outputs = [channel for channel in layout.channels if channel.direction == "output"]
            self.assertEqual([channel.name for channel in outputs], names, identity.type_name)
            self.assertEqual([channel.index for channel in outputs], indexes, identity.type_name)
            if identity.type_name == "EP2339":
                inputs = [channel for channel in layout.channels if channel.direction == "input"]
                self.assertEqual(
                    [channel.name for channel in inputs],
                    [f"Input {number} · connector {number}" for number in range(16)],
                )

    def test_pdo_map_places_outputs_after_a_gap(self) -> None:
        identity = _identity(0x07D43052, "EL2004")
        entries = [
            MappedEntry("output", 0x7000, 1, 1, 4),
            MappedEntry("output", 0x7010, 1, 1, 5),
            MappedEntry("output", 0x7020, 1, 1, 6),
            MappedEntry("output", 0x7030, 1, 1, 7),
        ]
        layout = layout_process(identity, b"", bytes(1), entries)
        outputs = [channel for channel in layout.channels if channel.direction == "output"]
        self.assertEqual([channel.name for channel in outputs], ["Output 1", "Output 2", "Output 3", "Output 4"])
        self.assertEqual([channel.index for channel in outputs], [4, 5, 6, 7])

    def test_pdo_map_keeps_plain_outputs_at_bit_zero(self) -> None:
        identity = _identity(0x07D83052, "EL2008")
        entries = [
            MappedEntry("output", 0x7000 + (channel * 0x10), 1, 1, channel)
            for channel in range(8)
        ]
        layout = layout_process(identity, b"", bytes(1), entries)
        outputs = [channel for channel in layout.channels if channel.direction == "output"]
        self.assertEqual([channel.name for channel in outputs], [f"Output {number}" for number in range(1, 9)])
        self.assertEqual([channel.index for channel in outputs], list(range(8)))

    def test_beckhoff_series(self) -> None:
        cases = [
            ("EL", 1008, "digital_in", "Digital input"),
            ("EL", 1252, "digital_in", "Digital input"),
            ("EL", 1502, "counter", "Counter"),
            ("EL", 1814, "digital_in", "Digital input"),
            ("EL", 1859, "digital_both", "8 in + 8 out"),
            ("EL", 2008, "digital_out", "Digital output"),
            ("EL", 2502, "analog_out", "Signal output"),
            ("EL", 2904, "safety", "TwinSAFE"),
            ("EL", 3062, "analog_in", "Analog input"),
            ("EL", 4004, "analog_out", "Analog output"),
            ("EL", 4374, "analog_both", "2 analog in + 2 analog out"),
            ("EL", 5001, "encoder", "Position"),
            ("EL", 6001, "communication", "Communication"),
            ("EL", 6224, "iolink", "IO-Link"),
            ("EL", 1904, "safety", "TwinSAFE"),
            ("EL", 7201, "drive", "Motion"),
            ("EL", 9011, "system", "System"),
            ("EK", 1100, "coupler", "Coupler"),
            ("EK", 1122, "coupler", "Coupler"),
            ("EK", 1814, "digital_both", "4 in + outputs 5-8"),
            ("EK", 1818, "digital_both", "8 in + outputs 9-12"),
            ("EP", 2308, "digital_both", "4 in + outputs 5-8"),
            ("EP", 2316, "digital_both", "8 in + outputs 9-16"),
            ("EP", 2338, "digital_both", "8 in or out"),
            ("EP", 2339, "digital_both", "16 in or out"),
            ("ELM", 3704, "analog_in", "Analog input"),
            ("ELX", 1054, "digital_in", "Digital input"),
            ("ED", 6224, "iolink", "IO-Link"),
            ("EP", 1008, "digital_in", "Digital input"),
            ("EPP", 1008, "digital_in", "Digital input"),
            ("EQ", 2008, "digital_out", "Digital output"),
            ("ER", 3064, "analog_in", "Analog input"),
            ("EJ", 4004, "analog_out", "Analog output"),
            ("ES", 1008, "digital_in", "Digital input"),
            ("ELM", 3144, "analog_in", "Analog input"),
            ("EL", 1417, "digital_in", "Digital input"),
            ("EL", 1862, "digital_in", "Digital input"),
            ("EL", 2872, "digital_out", "Digital output"),
            ("EL", 1502, "counter", "Counter"),
            ("EL", 5101, "encoder", "Position"),
        ]
        for family, number, kind, group in cases:
            module = lookup(family, number)
            self.assertEqual(module.kind, kind, f"{family}{number}")
            self.assertEqual(module.group, group, f"{family}{number}")

    def test_dense_digital_cards_use_the_whole_image(self) -> None:
        wide = _identity(0x05893052)
        self.assertEqual(wide.type_name, "EL1417")
        layout = layout_process(wide, bytes(4), b"")
        self.assertEqual(len(layout.channels), 32)
        self.assertEqual(layout.raw, [])

        ribbon = _identity(0x07463052)
        self.assertEqual(ribbon.type_name, "EL1862")
        layout = layout_process(ribbon, bytes(2), b"")
        self.assertEqual(len(layout.channels), 16)

        outputs = _identity(0x0B383052)
        self.assertEqual(outputs.type_name, "EL2872")
        layout = layout_process(outputs, b"", bytes(2))
        self.assertEqual(len(layout.channels), 16)
        self.assertTrue(all(channel.writable for channel in layout.channels))

    def test_counter_and_encoder_and_setpoint_are_values(self) -> None:
        counter = _identity(0x05DE3052)
        self.assertEqual(counter.type_name, "EL1502")
        counts = (1).to_bytes(4, "little") + (2).to_bytes(4, "little")
        layout = layout_process(counter, counts, b"")
        self.assertEqual([channel.name for channel in layout.channels], ["Count 1", "Count 2"])
        self.assertEqual(get_uint32(counts, 1), 2)
        self.assertFalse(any(channel.writable for channel in layout.channels))

        encoder = _identity(0x13ED3052)
        self.assertEqual(encoder.type_name, "EL5101")
        layout = layout_process(encoder, (500).to_bytes(4, "little") + b"\x11\x22", b"")
        self.assertEqual([channel.name for channel in layout.channels], ["Position 1"])
        self.assertEqual(layout.raw[0].hex, "1122")

        setpoint = _identity(0x09C63052)
        self.assertEqual(setpoint.type_name, "EL2502")
        layout = layout_process(setpoint, b"", bytes(4))
        self.assertEqual(layout.io_class, "analog_out")
        self.assertEqual(len(layout.channels), 2)
        self.assertTrue(all(channel.writable and channel.kind == "int16" for channel in layout.channels))

    def test_eight_port_iolink_master(self) -> None:
        identity = _identity(0x18543052)
        self.assertEqual(identity.type_name, "EL6228")
        layout = layout_process(identity, bytes(10), b"")
        self.assertEqual(layout.io_class, "iolink")
        self.assertEqual(
            [channel.name for channel in layout.channels],
            ["Device event", "Communication lost", "Port 1", "Port 2", "Port 3", "Port 4", "Port 5", "Port 6", "Port 7", "Port 8"],
        )

    def test_unknown_housing_still_follows_the_order_number(self) -> None:
        identity = _identity(0x03F0AB52)
        self.assertIsNone(identity.family)
        self.assertEqual(identity.number, 1008)
        self.assertEqual(classify(identity.family, identity.number, identity.type_name), "digital_in")
        layout = layout_process(identity, bytes([0x01]), b"")
        self.assertEqual(len(layout.channels), 8)

    def test_el1859_splits_eight_and_eight(self) -> None:
        identity = _identity(0x07433052)
        self.assertEqual(identity.type_name, "EL1859")
        layout = layout_process(identity, bytes([0xFF]), bytes([0x00]))
        self.assertEqual(layout.io_class, "digital_both")
        self.assertEqual(sum(channel.direction == "input" for channel in layout.channels), 8)
        self.assertEqual(sum(channel.direction == "output" for channel in layout.channels), 8)

    def test_coupler_has_no_channels(self) -> None:
        identity = _identity(0x044C2C52)
        self.assertEqual(classify(identity.family, identity.number, identity.type_name), "coupler")
        layout = layout_process(identity, b"\x00\x00", b"\xff")
        self.assertEqual(layout.io_class, "coupler")
        self.assertEqual(layout.channels, [])
        self.assertEqual(layout.raw, [])
        self.assertFalse(terminal_allows_output(identity, "bool"))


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
