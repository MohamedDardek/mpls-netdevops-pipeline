"""
Live Post-Change Network Verification Suite (pytest against running GNS3 lab)
=============================================================================
Run AFTER deploying changes to verify live OSPF, MPLS LDP, MP-BGP VPNv4,
and VRF routing tables on the running GNS3 topology:

    pytest tests/test_live_network.py -v
"""

import os
import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from deploy import open_netmiko_via_jump

LIVE_DEVICES = {
    "core1": ("192.168.133.11", "cisco_xe", 3),
    "core2": ("192.168.133.12", "cisco_xe", 3),
    "core3": ("192.168.133.13", "cisco_xe", 3),
    "pea1":  ("192.168.133.21", "cisco_ios", 1),
    "peb1":  ("192.168.133.22", "cisco_ios", 1),
    "pec1":  ("192.168.133.23", "cisco_ios", 1),
}


def run_cmd(dev_id: str, cmd: str) -> str:
    ip, dtype, _ = LIVE_DEVICES[dev_id]
    conn, jump = open_netmiko_via_jump(ip, dtype)
    try:
        return conn.send_command(cmd, read_timeout=30)
    finally:
        conn.disconnect()
        jump.close()


@pytest.mark.parametrize("dev_id", list(LIVE_DEVICES.keys()))
def test_ospf_adjacencies_full_without_mgmt_leak(dev_id):
    expected_neighbors = LIVE_DEVICES[dev_id][2]
    out = run_cmd(dev_id, "show ip ospf neighbor")
    full_count = len(re.findall(r"\bFULL/", out))
    assert full_count >= expected_neighbors, f"{dev_id}: expected >= {expected_neighbors} FULL neighbors, got:\n{out}"
    assert "192.168.133." not in out, f"{dev_id}: OSPF leaked onto management network!\n{out}"


@pytest.mark.parametrize("dev_id", list(LIVE_DEVICES.keys()))
def test_mpls_ldp_sessions_operational(dev_id):
    expected_sessions = LIVE_DEVICES[dev_id][2]
    out = run_cmd(dev_id, "show mpls ldp neighbor")
    oper_count = len(re.findall(r"State:\s*Oper", out))
    assert oper_count >= expected_sessions, f"{dev_id}: expected >= {expected_sessions} Oper LDP sessions, got:\n{out}"


@pytest.mark.parametrize("core_id", ["core1", "core2", "core3"])
def test_vpnv4_bgp_sessions_established(core_id):
    out = run_cmd(core_id, "show ip bgp vpnv4 all summary")
    established = len(re.findall(r"^\d+\.\d+\.\d+\.\d+\s+4\s+65000\s+.*\s+\d+\s*$", out, re.MULTILINE))
    assert established >= 3, f"{core_id}: expected 3 established VPNv4 peers, got:\n{out}"


@pytest.mark.parametrize("pe_id,vrf_name", [
    ("pea1", "ENTERPRISE-A"),
    ("peb1", "ENTERPRISE-B"),
    ("pec1", "ENTERPRISE-C"),
])
def test_vrf_imports_all_three_enterprise_zones(pe_id, vrf_name):
    out = run_cmd(pe_id, f"show ip route vrf {vrf_name}")
    for net in ["10.10.1.0", "10.20.1.0", "10.30.1.0"]:
        assert net in out, f"{pe_id} VRF {vrf_name} missing route {net}"
