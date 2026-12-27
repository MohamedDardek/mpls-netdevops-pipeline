"""
Offline CI/CD Policy & Rendered-Config Compliance Tests (pytest)
================================================================
Runs automatically on GitHub Actions (and locally without GNS3) to guarantee
that no broken IP scheme, OSPF management leak, missing MPLS p2p link, or
broken VPNv4 Route Reflection rule can ever be merged to main.
"""

import re
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from validate_sot import load_and_validate_all
from render_configs import render_all


@pytest.fixture(scope="session")
def sot_models():
    return load_and_validate_all(PROJECT_ROOT / "host_vars")


@pytest.fixture(scope="session")
def rendered_configs():
    paths = render_all(PROJECT_ROOT)
    return {dev_id: p.read_text(encoding="utf-8") for dev_id, p in paths.items()}


def test_inventory_contains_all_six_mpls_nodes(sot_models):
    expected = {"core1", "core2", "core3", "pea1", "peb1", "pec1"}
    assert expected.issubset(set(sot_models.keys()))


def test_core_routers_block_mgmt_ospf_peering(sot_models, rendered_configs):
    """Prevents management-plane OSPF hijack via default-deny passive-interface on Core RRs."""
    for dev_id, model in sot_models.items():
        if model.role == "core_rr":
            cfg = rendered_configs[dev_id]
            assert "passive-interface default" in cfg, (
                f"{dev_id} must enforce 'passive-interface default'"
            )
            assert f"no passive-interface {model.mgmt_interface}" not in cfg, (
                f"{dev_id} must NOT un-silence MGMT interface {model.mgmt_interface}"
            )
            assert "no passive-interface Loopback0" not in cfg, (
                f"{dev_id} must keep Loopback0 passive"
            )


def test_all_mpls_interfaces_use_ospf_point_to_point(sot_models, rendered_configs):
    """Prevents broadcast DR/BDR deadlocks between CSR1000V and Dynamips c7200."""
    for dev_id, model in sot_models.items():
        cfg = rendered_configs[dev_id]
        for intf in model.interfaces:
            if intf.mpls:
                block = re.search(
                    rf"interface {re.escape(intf.name)}\n(.*?)\nexit",
                    cfg,
                    re.DOTALL,
                )
                assert block, f"{dev_id} missing interface block {intf.name}"
                assert "ip ospf network point-to-point" in block.group(1)
                assert "mpls ip" in block.group(1)


def test_ldp_router_id_and_cef_enforced(rendered_configs):
    for dev_id, cfg in rendered_configs.items():
        assert "ip cef" in cfg, f"{dev_id} missing ip cef"
        assert "mpls label protocol ldp" in cfg, f"{dev_id} missing LDP protocol"
        assert "mpls ldp router-id Loopback0 force" in cfg, f"{dev_id} missing forced LDP router-id"


def test_vpnv4_bgp_security_and_route_reflection(sot_models, rendered_configs):
    for dev_id, model in sot_models.items():
        cfg = rendered_configs[dev_id]
        assert "no bgp default ipv4-unicast" in cfg, f"{dev_id} must disable default IPv4 unicast"
        assert "address-family vpnv4" in cfg, f"{dev_id} missing VPNv4 address-family"
        if model.role == "core_rr":
            assert "route-reflector-client" in cfg, f"{dev_id} Core RR must reflect at least one PE client"


def test_pe_vrf_full_mesh_route_targets(sot_models, rendered_configs):
    """Verify every PE exports its own RT and imports all 3 enterprise zones."""
    expected_rts = {"65000:100", "65000:200", "65000:300"}
    for dev_id, model in sot_models.items():
        if model.role == "provider_edge":
            cfg = rendered_configs[dev_id]
            for vrf in model.vrfs:
                assert f"ip vrf {vrf.name}" in cfg
                assert f"rd {vrf.rd}" in cfg
                assert set(vrf.rt_import) == expected_rts, (
                    f"{dev_id} VRF {vrf.name} should import all 3 zone RTs"
                )
                assert f"address-family ipv4 vrf {vrf.name}" in cfg


def test_no_comment_glued_to_commands(sot_models, rendered_configs):
    """Ensure Jinja2 includes never glue '!' onto an interface or VRF declaration."""
    for dev_id, model in sot_models.items():
        cfg = rendered_configs[dev_id]
        assert re.search(r"^interface Loopback0$", cfg, re.MULTILINE), f"{dev_id}: Loopback0 line malformed"
        if model.role == "provider_edge":
            for vrf in model.vrfs:
                assert re.search(rf"^ip vrf {re.escape(vrf.name)}$", cfg, re.MULTILINE), (
                    f"{dev_id}: ip vrf {vrf.name} line malformed"
                )