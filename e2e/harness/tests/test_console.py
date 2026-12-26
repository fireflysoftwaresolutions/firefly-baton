"""The console helpers of the harness: each enrolled seat asks for its device code from an address of its own."""

from __future__ import annotations

import ipaddress

from e2e.harness.console import SEAT_ADDRESSES, seat_address


def test_every_seat_asks_from_its_own_loopback_address_in_the_clis_network() -> None:
    addresses = [seat_address() for _ in range(SEAT_ADDRESSES)]
    assert len(set(addresses)) == SEAT_ADDRESSES
    network = ipaddress.ip_network("127.0.0.0/24")
    assert all(ipaddress.ip_address(address) in network for address in addresses)
    assert "127.0.0.1" not in addresses, "the CLI's own address keeps its budget"
