# MPLS L3VPN Zero-Touch NetDevOps CI/CD Pipeline

[![NetDevOps CI](https://github.com/MohamedDardek/mpls-netdevops-pipeline/actions/workflows/netdevops-ci.yml/badge.svg)](https://github.com/MohamedDardek/mpls-netdevops-pipeline/actions/workflows/netdevops-ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Nornir](https://img.shields.io/badge/Nornir-3.4-0EA5E9?style=flat)](#)
[![Pydantic](https://img.shields.io/badge/Pydantic-v2_SoT-E92063?style=flat)](#)
[![Pytest](https://img.shields.io/badge/Pytest-Compliance_%26_Live-0A9EDC?style=flat)](#)

An Infrastructure-as-Code (**IaC**) and **NetDevOps CI/CD pipeline** that automates configuration generation, policy-as-code compliance testing, drift detection, zero-touch deployment, and post-change validation for a **6-router AS 65000 MPLS L3VPN provider backbone** (`CORE-1..3` CSR1000V Route Reflectors + `PE-A1..C1` c7200 Provider Edge routers).

Designed as the GitOps companion to [gns3-isp-mpls-noc](https://github.com/MohamedDardek/gns3-isp-mpls-noc) — runs **100% natively on Windows** (via Nornir + Paramiko SSH jump-host tunneling) and validates every change automatically in **GitHub Actions**.

---

## CI/CD Pipeline Architecture

```mermaid
flowchart LR
    A["1. Edit Source-of-Truth<br/>host_vars/*.yaml"] --> B["2. YAML Lint +<br/>Pydantic v2 Schema<br/>& Duplicate IP Check"]
    B --> C["3. Jinja2 Render<br/>Golden IOS/IOS-XE<br/>Configs"]
    C --> D["4. Offline pytest<br/>Policy-as-Code<br/>Compliance Gate"]
    D -->|GitHub Actions PASS| E["5. Nornir Dry-Run<br/>Live Drift Diff<br/>via Jump Host"]
    E --> F["6. Nornir --apply<br/>Zero-Touch Push"]
    F --> G["7. Live pytest<br/>OSPF / LDP / VPNv4<br/>Post-Change Audit"]
```

---

## What Makes This Production-Style NetDevOps

1. **Declarative Source of Truth (`host_vars/*.yaml`):** All Loopback0 IPs, point-to-point `/30` transit subnets, OSPF areas, VRF RDs/RTs, and MP-BGP VPNv4 peers live in structured YAML — zero hardcoded CLI blobs.
2. **Strict Pydantic v2 Gatekeeper (`scripts/validate_sot.py`):** Blocks invalid IPv4 addresses, malformed `ASN:NN` Route Distinguishers/Targets, duplicate Loopback0 or global transit IPs across routers, and missing security/routing guardrails *before* configs are even rendered.
3. **Policy-as-Code Compliance (`tests/test_ci_compliance.py`):** Enforces real-world carrier rules automatically in GitHub Actions:
   - Management interfaces (`GigabitEthernet4`) **must** be passive in OSPF to prevent management-plane hijacks.
   - All MPLS transit interfaces **must** use `ip ospf network point-to-point` to avoid DR/BDR deadlocks.
   - `ip cef`, `mpls ldp router-id Loopback0 force`, and `no bgp default ipv4-unicast` are mandatory across all nodes.
   - Every PE VRF must import all three enterprise Route Targets (`65000:100`, `65000:200`, `65000:300`).
4. **Drift Detection & Zero-Touch Deploy (`scripts/deploy.py`):** Uses Nornir threaded workers (`num_workers: 4` to respect OpenSSH `MaxSessions`) over Paramiko `direct-tcpip` jump-host channels for `--dry-run` drift auditing and Dynamips-safe `--apply` deployments.
5. **Automated Post-Change Validation (`tests/test_live_network.py`):** Verifies live OSPF `FULL` adjacencies, MPLS LDP `Oper` sessions, established VPNv4 BGP peers, and VRF route imports via `pytest`.

---

## Quick Start (Windows / Linux)

```powershell
# 1. Install dependencies
pip install -r requirements.txt

# 2. Validate Source-of-Truth YAML & render golden configs
python scripts/validate_sot.py
python scripts/render_configs.py

# 3. Run offline CI compliance tests (no GNS3 required)
pytest tests/test_ci_compliance.py -v

# 4. Run live drift check against your running GNS3 ISP lab (read-only)
python scripts/deploy.py

# 5. Push golden configs (single router or full backbone)
python scripts/deploy.py --host core1 --apply
python scripts/deploy.py --apply

# 6. Run live post-change verification suite against GNS3
pytest tests/test_live_network.py -v
```

---

## Repository Layout

```text
mpls-netdevops-pipeline/
├── .github/workflows/netdevops-ci.yml   # 5-stage GitHub Actions CI workflow
├── inventory/                           # Nornir SimpleInventory (hosts, groups, defaults)
├── host_vars/                           # Source-of-Truth YAML per router (core1..3, pea1..c1)
├── templates/                           # Modular Cisco IOS / IOS-XE Jinja2 templates
├── scripts/
│   ├── validate_sot.py                  # Pydantic v2 schema + cross-device IP uniqueness validator
│   ├── render_configs.py                # Golden config generator
│   └── deploy.py                        # Nornir + SSH jump-host drift checker & deployer
├── tests/
│   ├── test_ci_compliance.py            # Offline Policy-as-Code pytest suite (GitHub Actions)
│   └── test_live_network.py             # Live GNS3 post-change pytest verification
└── rendered_configs/                    # Generated golden .cfg output directory
```

---

## Author

**Mohamed Dardek** — 5th-Year Network Engineering Student  
[GitHub](https://github.com/MohamedDardek)
