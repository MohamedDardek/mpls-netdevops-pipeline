"""
Source-of-Truth (SoT) Schema & Cross-Device Integrity Validator
===============================================================
Validates every host_vars/*.yaml file with Pydantic v2 before any Jinja2
rendering or router deployment is allowed to proceed.

Catches:
  - Invalid IPv4 addresses, subnet masks, ASNs, or RD/RT syntax
  - Duplicate Loopback0, management, or transit interface IPs across the topology
  - Missing passive-interface on management NICs (prevents OSPF MGMT hijack)
  - Missing point-to-point OSPF mode on MPLS backbone interfaces
"""

import ipaddress
import re
import sys
from pathlib import Path
from typing import List, Literal, Optional

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

RD_RT_PATTERN = re.compile(r"^\d+:\d+$")


class OspfNetwork(BaseModel):
    prefix: str
    wildcard: str
    area: int = Field(ge=0)

    @field_validator("prefix", "wildcard")
    @classmethod
    def check_ipv4(cls, v: str) -> str:
        ipaddress.IPv4Address(v)
        return v


class OspfConfig(BaseModel):
    process_id: int = Field(ge=1, le=65535)
    router_id: str
    passive_interfaces: List[str] = Field(default_factory=list)
    networks: List[OspfNetwork] = Field(min_length=1)

    @field_validator("router_id")
    @classmethod
    def check_rid(cls, v: str) -> str:
        ipaddress.IPv4Address(v)
        return v


class InterfaceConfig(BaseModel):
    name: str
    description: str
    ip: str
    mask: str
    ospf_p2p: bool = False
    mpls: bool = False
    vrf: Optional[str] = None

    @field_validator("ip", "mask")
    @classmethod
    def check_ipv4(cls, v: str) -> str:
        ipaddress.IPv4Address(v)
        return v


class VrfConfig(BaseModel):
    name: str
    rd: str
    rt_export: List[str] = Field(min_length=1)
    rt_import: List[str] = Field(min_length=1)
    ce_neighbor_ip: str
    ce_remote_as: int = Field(ge=1, le=4294967295)

    @field_validator("rd")
    @classmethod
    def check_rd(cls, v: str) -> str:
        if not RD_RT_PATTERN.match(v):
            raise ValueError(f"Invalid RD format: {v} (expected ASN:NN)")
        return v

    @field_validator("rt_export", "rt_import")
    @classmethod
    def check_rts(cls, vals: List[str]) -> List[str]:
        for rt in vals:
            if not RD_RT_PATTERN.match(rt):
                raise ValueError(f"Invalid RT format: {rt} (expected ASN:NN)")
        return vals

    @field_validator("ce_neighbor_ip")
    @classmethod
    def check_ce_ip(cls, v: str) -> str:
        ipaddress.IPv4Address(v)
        return v


class BgpPeer(BaseModel):
    ip: str
    remote_as: int = Field(ge=1, le=4294967295)
    send_community: Literal["both", "extended", "standard"]
    rr_client: bool = False

    @field_validator("ip")
    @classmethod
    def check_peer_ip(cls, v: str) -> str:
        ipaddress.IPv4Address(v)
        return v


class BgpConfig(BaseModel):
    router_id: str
    ibgp_peers: List[BgpPeer] = Field(min_length=1)

    @field_validator("router_id")
    @classmethod
    def check_rid(cls, v: str) -> str:
        ipaddress.IPv4Address(v)
        return v


class RouterSourceOfTruth(BaseModel):
    hostname: str
    role: Literal["core_rr", "provider_edge"]
    mgmt_ip: str
    mgmt_interface: str
    loopback0: str
    asn: int = Field(ge=1, le=4294967295)
    ospf: OspfConfig
    interfaces: List[InterfaceConfig] = Field(min_length=1)
    bgp: BgpConfig
    vrfs: List[VrfConfig] = Field(default_factory=list)

    @field_validator("mgmt_ip", "loopback0")
    @classmethod
    def check_ip(cls, v: str) -> str:
        ipaddress.IPv4Address(v)
        return v

    @model_validator(mode="after")
    def enforce_engineering_policies(self) -> "RouterSourceOfTruth":
        # Policy 1: Core routers advertising 0.0.0.0/0 MUST silence MGMT interface in OSPF
        if self.role == "core_rr":
            if self.mgmt_interface not in self.ospf.passive_interfaces:
                raise ValueError(
                    f"{self.hostname}: MGMT interface {self.mgmt_interface} MUST be in ospf.passive_interfaces"
                )
        # Policy 2: Every MPLS-enabled transit link MUST use OSPF point-to-point
        for intf in self.interfaces:
            if intf.mpls and not intf.ospf_p2p:
                raise ValueError(
                    f"{self.hostname} {intf.name}: MPLS link MUST set ospf_p2p=true"
                )
            if intf.ip == self.loopback0:
                raise ValueError(
                    f"{self.hostname} {intf.name}: IP {intf.ip} conflicts with Loopback0!"
                )
        # Policy 3: Provider Edge routers must define at least one VRF and bind an interface to it
        if self.role == "provider_edge":
            if not self.vrfs:
                raise ValueError(f"{self.hostname}: provider_edge router must define at least one VRF")
            vrf_names = {v.name for v in self.vrfs}
            for intf in self.interfaces:
                if intf.vrf and intf.vrf not in vrf_names:
                    raise ValueError(f"{self.hostname} {intf.name}: references undefined VRF {intf.vrf}")
        return self


def load_and_validate_all(host_vars_dir: Path) -> dict[str, RouterSourceOfTruth]:
    models: dict[str, RouterSourceOfTruth] = {}
    seen_loopbacks: dict[str, str] = {}
    seen_mgmt_ips: dict[str, str] = {}
    seen_transit_ips: dict[str, str] = {}

    yaml_files = sorted(host_vars_dir.glob("*.yaml"))
    if not yaml_files:
        raise FileNotFoundError(f"No host_vars YAML files found in {host_vars_dir}")

    for path in yaml_files:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        model = RouterSourceOfTruth.model_validate(raw)

        # Cross-device uniqueness checks
        if model.loopback0 in seen_loopbacks:
            raise ValueError(f"Duplicate Loopback0 {model.loopback0}: {model.hostname} vs {seen_loopbacks[model.loopback0]}")
        seen_loopbacks[model.loopback0] = model.hostname

        if model.mgmt_ip in seen_mgmt_ips:
            raise ValueError(f"Duplicate mgmt_ip {model.mgmt_ip}: {model.hostname} vs {seen_mgmt_ips[model.mgmt_ip]}")
        seen_mgmt_ips[model.mgmt_ip] = model.hostname

        for intf in model.interfaces:
            if not intf.vrf:  # Global routing table transit IPs must be globally unique
                if intf.ip in seen_transit_ips:
                    raise ValueError(
                        f"Duplicate global interface IP {intf.ip}: {model.hostname}:{intf.name} vs {seen_transit_ips[intf.ip]}"
                    )
                seen_transit_ips[intf.ip] = f"{model.hostname}:{intf.name}"

        models[path.stem] = model

    return models


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    try:
        validated = load_and_validate_all(project_root / "host_vars")
        print(f"[OK] Validated {len(validated)} router Source-of-Truth models (0 schema/policy errors):")
        for key, m in validated.items():
            print(f"  - {key:<6} ({m.hostname:<7} | {m.role:<13} | Lo0: {m.loopback0:<10} | Mgmt: {m.mgmt_ip})")
    except Exception as exc:
        print(f"[FAIL] Source-of-Truth validation failed:\n  {exc}", file=sys.stderr)
        sys.exit(1)
