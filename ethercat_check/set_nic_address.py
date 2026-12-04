"""Apply one adapter's IPv4 address with the account that started this process.

The launcher runs this as the current user first. Windows asks for an
administrator only after this attempt is refused. The result is written to
nic-apply.log so the launcher can show it.
"""

from __future__ import annotations

import argparse
import sys

from ethercat_check.nic_address import NicAddressError, dhcp_command, run_netsh, static_command
from ethercat_check.settings import app_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Set one adapter's IPv4 address.")
    parser.add_argument("--name", required=True)
    parser.add_argument("--dhcp", action="store_true")
    parser.add_argument("--ip", default="")
    parser.add_argument("--mask", default="255.255.255.0")
    parser.add_argument("--gateway", default="")
    args = parser.parse_args()
    try:
        if args.dhcp:
            command = dhcp_command(args.name)
        else:
            command = static_command(args.name, args.ip, args.mask, args.gateway)
        message = run_netsh(command)
        code = 0
    except NicAddressError as exc:
        message = str(exc)
        code = 1
    _write_log(message)
    print(message)
    raise SystemExit(code)


def _write_log(message: str) -> None:
    path = app_dir() / "nic-apply.log"
    try:
        path.write_text(message.strip() + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"Could not write {path.name}: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
