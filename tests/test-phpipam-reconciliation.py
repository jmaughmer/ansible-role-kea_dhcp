#!/usr/bin/env python3
"""Regression tests for phpIPAM reservation reconciliation (stdlib only)."""
import importlib.util
import os
import sys

sys.dont_write_bytecode = True
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files", "kea-phpipam-sync.py")
spec = importlib.util.spec_from_file_location("kea_phpipam_sync_reconciliation", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

MAC = "aa:bb:cc:dd:ee:ff"
MAPPING6 = {"phpipam_subnet_id": 7, "kea_subnet_id": 1, "family": 6}
MAPPING4 = {"phpipam_subnet_id": 7, "kea_subnet_id": 1, "family": 4}


class FakeKea(mod.Kea):
    def __init__(self, current):
        self.current = current
        self.commands = []

    def reservations(self, service, subnet_id):
        return self.current

    def command(self, service, command, arguments):
        self.commands.append((command, arguments))
        return {"result": 0}


def addresses(items):
    mod.phpipam_addresses = lambda cfg, subnet: items


def expect_error(function, text):
    try:
        function()
    except RuntimeError as err:
        assert text in str(err), err
    else:
        raise AssertionError(f"expected RuntimeError containing {text!r}")


def main():
    # 1. Multiple IPv6 addresses for one MAC are retained in one reservation.
    addresses([
        {"mac": "AA-BB-CC-DD-EE-FF", "ip": "2001:db8::11"},
        {"mac": MAC, "ip": "2001:db8::10"},
    ])
    wanted = mod.desired_reservations({}, MAPPING6)
    assert wanted[MAC]["ip-addresses"] == ["2001:db8::10", "2001:db8::11"], wanted

    # 2. Backend duplicate/order/case differences do not cause churn.
    current = [{
        "hw-address": MAC.upper(),
        "ip-addresses": ["2001:db8::11", "2001:db8::10"],
    }]
    kea = FakeKea(current + current)
    assert mod.sync_subnet(kea, {"delete_missing": True}, MAPPING6, False) == (0, 0, 0)
    assert kea.commands == [], kea.commands

    # 3. Adding the missing address replaces one reservation with the full list.
    kea = FakeKea([{"hw-address": MAC, "ip-addresses": ["2001:db8::10"]}])
    result = mod.sync_subnet(kea, {"delete_missing": True, "max_deletes": 1}, MAPPING6, False)
    assert result == (1, 1, 0), result
    assert [command for command, _ in kea.commands] == ["reservation-del", "reservation-add"]
    added = kea.commands[1][1]["reservation"]
    assert added["ip-addresses"] == ["2001:db8::10", "2001:db8::11"], added

    # 4. Conflicting current records are rejected before any mutation.
    kea = FakeKea([
        {"hw-address": MAC, "ip-addresses": ["2001:db8::10"]},
        {"hw-address": MAC, "ip-addresses": ["2001:db8::12"]},
    ])
    expect_error(lambda: mod.sync_subnet(kea, {"delete_missing": True}, MAPPING6, False),
                 "ambiguous records")
    assert kea.commands == [], kea.commands

    # 5. The cap includes replacements, not just stale MACs.
    addresses([
        {"mac": "aa:bb:cc:dd:ee:01", "ip": "192.0.2.101"},
        {"mac": "aa:bb:cc:dd:ee:02", "ip": "192.0.2.102"},
    ])
    kea = FakeKea([
        {"hw-address": "aa:bb:cc:dd:ee:01", "ip-address": "192.0.2.1"},
        {"hw-address": "aa:bb:cc:dd:ee:02", "ip-address": "192.0.2.2"},
    ])
    expect_error(lambda: mod.sync_subnet(
        kea, {"delete_missing": True, "max_deletes": 1}, MAPPING4, False),
        "max_deletes")
    assert kea.commands == [], kea.commands

    # 6. A stale removal and a replacement also share one cap.
    addresses([{"mac": "aa:bb:cc:dd:ee:01", "ip": "192.0.2.101"}])
    kea = FakeKea([
        {"hw-address": "aa:bb:cc:dd:ee:01", "ip-address": "192.0.2.1"},
        {"hw-address": "aa:bb:cc:dd:ee:99", "ip-address": "192.0.2.99"},
    ])
    expect_error(lambda: mod.sync_subnet(
        kea, {"delete_missing": True, "max_deletes": 1}, MAPPING4, False),
        "max_deletes")
    assert kea.commands == [], kea.commands

    # 7. Ambiguous IPv4 input fails explicitly instead of keeping only the last IP.
    addresses([
        {"mac": MAC, "ip": "192.0.2.10"},
        {"mac": MAC, "ip": "192.0.2.11"},
    ])
    expect_error(lambda: mod.desired_reservations({}, MAPPING4), "multiple IPv4 addresses")

    print("test-phpipam-reconciliation: 7 cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
