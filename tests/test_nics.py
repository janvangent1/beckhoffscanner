"""Adapter list parsing and the netsh command, without changing a real NIC."""

from __future__ import annotations

import unittest

from ethercat_check.elevate import command_line
from ethercat_check.nic_address import NicAddressError, dhcp_command, needs_elevation, static_command
from ethercat_check.nics import Nic, _merge, parse_windows_report
from ethercat_check.npcap_setup import INSTALLER_ARGUMENTS, installer_name


_ONE = {
    "adapters": {
        "Name": "Ethernet",
        "InterfaceDescription": "Intel Ethernet",
        "InterfaceGuid": "{F0087666-4E4A-4647-B45B-4A04627616CF}",
        "Status": "Up",
    },
    "addresses": {
        "InterfaceAlias": "Ethernet",
        "IPAddress": "10.1.2.3",
    },
}

_MANY = {
    "adapters": [
        {
            "Name": "Ethernet",
            "InterfaceDescription": "Intel Ethernet",
            "InterfaceGuid": "{F0087666-4E4A-4647-B45B-4A04627616CF}",
            "Status": "Up",
        },
        {
            "Name": "WAN Miniport",
            "InterfaceDescription": "WAN Miniport (Network Monitor)",
            "InterfaceGuid": "{AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE}",
            "Status": "Up",
        },
        {
            "Name": "Ethernet 11",
            "InterfaceDescription": "VirtualBox Host-Only Ethernet Adapter",
            "InterfaceGuid": "{11111111-2222-3333-4444-555555555555}",
            "Status": "Up",
        },
        {
            "Name": "Local Area Connection* 1",
            "InterfaceDescription": "Microsoft Wi-Fi Direct Virtual Adapter",
            "InterfaceGuid": "{22222222-2222-3333-4444-555555555555}",
            "Status": "Up",
        },
    ],
    "addresses": [
        {"InterfaceAlias": "Ethernet", "IPAddress": "169.254.1.2"},
        {"InterfaceAlias": "Ethernet", "IPAddress": "192.168.1.20"},
        {"InterfaceAlias": "Ethernet", "IPAddress": "127.0.0.1"},
    ],
}


class NicParseTests(unittest.TestCase):
    def test_one_adapter_object(self) -> None:
        nics = parse_windows_report(_ONE)
        self.assertEqual(len(nics), 1)
        self.assertEqual(nics[0].windows_name, "Ethernet")
        self.assertEqual(nics[0].guid, "{F0087666-4E4A-4647-B45B-4A04627616CF}")
        self.assertEqual(nics[0].ipv4, "10.1.2.3")

    def test_array_skips_noise_and_prefers_real_ipv4(self) -> None:
        nics = parse_windows_report(_MANY)
        names = [nic.windows_name for nic in nics]
        self.assertEqual(names, ["Ethernet"])
        self.assertEqual(nics[0].ipv4, "192.168.1.20")

    def test_physical_adapter_ranks_ahead_of_virtual(self) -> None:
        physical = Nic("Ethernet", "Intel Ethernet", "{AAA}", r"\Device\NPF_{AAA}", "10.0.0.2", "Up")
        virtual = Nic(
            "VMnet",
            "VMware Virtual Ethernet Adapter",
            "{BBB}",
            r"\Device\NPF_{BBB}",
            "192.168.100.1",
            "Up",
        )
        wifi = Nic("Wi-Fi", "Intel Wi-Fi", "{CCC}", r"\Device\NPF_{CCC}", "10.0.0.8", "Up")
        ordered = _merge([physical, virtual, wifi], [])
        # _merge keeps windows nics and fills npf from the second list. Ranking still applies.
        self.assertEqual([nic.windows_name for nic in ordered], ["Ethernet", "Wi-Fi", "VMnet"])

    def test_npf_guid_is_matched(self) -> None:
        windows = parse_windows_report(_ONE)
        merged = _merge(
            windows,
            [(r"\Device\NPF_{F0087666-4E4A-4647-B45B-4A04627616CF}", "Intel Ethernet")],
        )
        self.assertEqual(merged[0].npf_name, r"\Device\NPF_{F0087666-4E4A-4647-B45B-4A04627616CF}")


class AddressCommandTests(unittest.TestCase):
    def test_static_name_is_one_argument(self) -> None:
        command = static_command("Ethernet 2", "192.168.0.10", "255.255.255.0", "")
        self.assertEqual(
            command,
            [
                "netsh",
                "interface",
                "ipv4",
                "set",
                "address",
                "name=Ethernet 2",
                "source=static",
                "address=192.168.0.10",
                "mask=255.255.255.0",
                "gateway=none",
            ],
        )
        self.assertEqual(command.count("name=Ethernet 2"), 1)

    def test_rejects_a_name_that_could_add_a_command(self) -> None:
        with self.assertRaises(NicAddressError):
            static_command("Ethernet & calc", "192.168.0.10", "255.255.255.0", "")

    def test_rejects_a_bad_address(self) -> None:
        with self.assertRaises(NicAddressError):
            static_command("Ethernet", "192.168.0", "255.255.255.0", "")

    def test_dhcp_command(self) -> None:
        self.assertEqual(
            dhcp_command("Ethernet 2"),
            ["netsh", "interface", "ipv4", "set", "address", "name=Ethernet 2", "source=dhcp"],
        )

    def test_only_an_access_refusal_asks_for_administrator(self) -> None:
        self.assertTrue(
            needs_elevation("The requested operation requires elevation (Run as administrator).")
        )
        self.assertTrue(needs_elevation("De gevraagde bewerking vereist verhoging."))
        self.assertFalse(
            needs_elevation("The filename, directory name, or volume label syntax is incorrect.")
        )
        self.assertTrue(needs_elevation("", 740))

    def test_elevated_parameters_quote_the_name(self) -> None:
        line = command_line(
            ["-m", "ethercat_check.set_nic_address", "--name", "Ethernet 2", "--dhcp"]
        )
        self.assertIn('"Ethernet 2"', line)
        self.assertNotIn("--password", line)

    def test_installer_name_picks_the_newest_exe(self) -> None:
        page = """
        <a href="npcap-1.79.exe">old</a>
        <a href="npcap-1.90.exe">new</a>
        <a href="npcap-1.90-DebugSymbols.zip">symbols</a>
        """
        self.assertEqual(installer_name(page), "npcap-1.90.exe")
        self.assertEqual(INSTALLER_ARGUMENTS, "/winpcap_mode=yes")
        self.assertNotIn("/S", INSTALLER_ARGUMENTS)


if __name__ == "__main__":
    unittest.main()
