#!/usr/bin/env python3
"""Unit tests for the reservation-get-page walk in files/kea-phpipam-sync.py.

Mocks the Kea API answers so the pagination guard is exercised without a
daemon: normal multi-page walks, last pages without "next", repeated cursors,
empty pages with and without continuations, and error answers. Stdlib only.

    python3 tests/test-phpipam-pagination.py
"""
import importlib.util
import os
import sys

sys.dont_write_bytecode = True

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files", "kea-phpipam-sync.py")
spec = importlib.util.spec_from_file_location("kea_phpipam_sync", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeKea(mod.Kea):
    """Serves canned pages; fails loudly if the walk asks for more than allowed."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = 0

    def command(self, service, command, arguments):
        self.calls += 1
        if self.calls > len(self.pages):
            raise AssertionError(
                f"infinite loop guard failed: call {self.calls} beyond {len(self.pages)} pages")
        return self.pages[self.calls - 1]


def host(i):
    return {"hw-address": f"aa:bb:cc:dd:ee:{i:02d}", "ip-address": f"192.0.2.{i}"}


def page(hosts, next_cursor=None):
    args = {"hosts": hosts}
    if next_cursor is not None:
        args["next"] = {"source-index": next_cursor[0], "from": next_cursor[1]}
    return {"result": 0, "arguments": args}


def main():
    # 1. Two full pages, then the server answers "empty" (result 3): normal walk.
    kea = FakeKea([page([host(1)], (1, 1)), page([host(2)], (2, 2)), {"result": 3}])
    got = kea.reservations("dhcp4", 1)
    assert [h["ip-address"] for h in got] == ["192.0.2.1", "192.0.2.2"], got
    assert kea.calls == 3, kea.calls

    # 2. A last page without "next" is accepted for Kea versions which use that
    #    form of end-of-list response.
    kea = FakeKea([page([host(1)], (1, 1)), page([host(2)])])
    got = kea.reservations("dhcp4", 1)
    assert len(got) == 2, got
    assert kea.calls == 2, kea.calls

    # 3. A repeated cursor is an API error, not a partial successful result.
    kea = FakeKea([
        page([host(1)], (1, 1)), page([host(2)], (1, 1)), page([host(3)])
    ])
    try:
        kea.reservations("dhcp4", 1)
    except RuntimeError as err:
        assert "did not advance" in str(err), err
    else:
        raise SystemExit("FAIL: repeated cursor did not raise")
    assert kea.calls == 2, kea.calls

    # 4. A first-page cursor pointing back at the implicit first request also
    #    makes no progress and must fail instead of returning page one alone.
    kea = FakeKea([page([host(1)], (0, 0))])
    try:
        kea.reservations("dhcp4", 1)
    except RuntimeError as err:
        assert "did not advance" in str(err), err
    else:
        raise SystemExit("FAIL: initial repeated cursor did not raise")
    assert kea.calls == 1, kea.calls

    # 5. A result-3 empty page is a clean end of the walk.
    kea = FakeKea([{"result": 3, "arguments": {"hosts": [], "count": 0}}])
    got = kea.reservations("dhcp4", 1)
    assert got == [] and kea.calls == 1, (got, kea.calls)

    # 6. An error answer still raises.
    kea = FakeKea([{"result": 1, "text": "boom"}])
    try:
        kea.reservations("dhcp4", 1)
    except RuntimeError as err:
        assert "boom" in str(err), err
    else:
        raise SystemExit("FAIL: error answer did not raise")

    # 7. An empty intermediate page is followed when it has a new cursor.
    kea = FakeKea([page([], (1, 1)), page([host(1)])])
    got = kea.reservations("dhcp4", 1)
    assert [h["ip-address"] for h in got] == ["192.0.2.1"], got
    assert kea.calls == 2, kea.calls

    # 8. An empty page with a positive count and no continuation is incomplete.
    incomplete = page([])
    incomplete["arguments"]["count"] = 1
    kea = FakeKea([incomplete])
    try:
        kea.reservations("dhcp4", 1)
    except RuntimeError as err:
        assert "nonzero count" in str(err), err
    else:
        raise SystemExit("FAIL: incomplete empty page did not raise")
    assert kea.calls == 1, kea.calls

    print("test-phpipam-pagination: 8 cases pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
