"""
Zero-Touch Nornir Deployer (SSH Jump-Host Edition)
==================================================
Supports two modes:
  - Dry-run (default): Pulls live running-config via jump host and reports
    any missing intended configuration lines without making changes.
  - Apply (--apply):   Pushes rendered golden configs using Dynamips-safe
    Netmiko handling (exit_config_mode=False + reconnect write memory fallback).

Usage:
  python scripts/deploy.py                   # Dry-run drift check on all 6 MPLS nodes
  python scripts/deploy.py --host core1      # Dry-run drift check on CORE-1 only
  python scripts/deploy.py --apply           # Push configs to all 6 MPLS nodes
"""

import argparse
import os
import sys
import time
from pathlib import Path

import paramiko
from netmiko import ConnectHandler
from nornir import InitNornir
from nornir.core.task import Result, Task

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_configs import render_all

JUMP_HOST = os.getenv("GNS3_VM_HOST", "192.168.133.129")
JUMP_PORT = int(os.getenv("GNS3_VM_PORT", "22"))
JUMP_USER = os.getenv("GNS3_VM_USER", "gns3")
JUMP_PASS = os.getenv("GNS3_VM_PASS", "gns3")

DEV_USER = os.getenv("DEVICE_USER", "cisco")
DEV_PASS = os.getenv("DEVICE_PASS", "cisco")
DEV_SECRET = os.getenv("DEVICE_SECRET", "cisco")

# Default/structural Cisco IOS & IOS-XE lines omitted from `show running-config`
IOS_DEFAULT_HIDDEN = {
    "exit",
    "exit-address-family",
    "no shutdown",
    "ip cef",
    "mpls label protocol ldp",
}


def open_netmiko_via_jump(host_ip: str, netmiko_type: str):
    jump = paramiko.SSHClient()
    jump.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    jump.connect(
        JUMP_HOST,
        port=JUMP_PORT,
        username=JUMP_USER,
        password=JUMP_PASS,
        timeout=20,
        look_for_keys=False,
        allow_agent=False,
    )
    transport = jump.get_transport()
    channel = transport.open_channel("direct-tcpip", (host_ip, 22), ("127.0.0.1", 0), timeout=20)
    conn = ConnectHandler(
        device_type=netmiko_type,
        host=host_ip,
        username=DEV_USER,
        password=DEV_PASS,
        secret=DEV_SECRET,
        sock=channel,
        timeout=300,
        banner_timeout=30,
        conn_timeout=30,
        auth_timeout=30,
    )
    conn.enable()
    return conn, jump


def parse_commands(cfg_text: str) -> list[str]:
    return [
        line.strip()
        for line in cfg_text.splitlines()
        if line.strip() and not line.strip().startswith("!") and line.strip().lower() != "end"
    ]


def deploy_device(task: Task, rendered_dir: Path, apply_changes: bool) -> Result:
    cfg_file = rendered_dir / f"{task.host.name}.cfg"
    if not cfg_file.exists():
        return Result(host=task.host, failed=True, result=f"Missing rendered config: {cfg_file}")

    intended_text = cfg_file.read_text(encoding="utf-8")
    netmiko_type = task.host.get("netmiko_type", "cisco_ios")
    saved = False
    cmds: list[str] = []

    conn, jump = open_netmiko_via_jump(task.host.hostname, netmiko_type)
    try:
        if not apply_changes:
            running = conn.send_command("show running-config", read_timeout=30)
            intended_cmds = parse_commands(intended_text)
            missing = [
                cmd for cmd in intended_cmds
                if cmd not in IOS_DEFAULT_HIDDEN
                and cmd not in running
            ]
            if not missing:
                return Result(host=task.host, changed=False, result="IN-SYNC: all intended lines present in running-config")
            diff_preview = "\n".join(f"  + {line}" for line in missing)
            return Result(host=task.host, changed=False, result=f"DRIFT DETECTED ({len(missing)} missing lines):\n{diff_preview}")

        # Apply mode (Dynamips-safe handling)
        cmds = parse_commands(intended_text)
        conn.send_config_set(cmds, read_timeout=300, cmd_verify=False, exit_config_mode=False)
        try:
            try:
                conn.exit_config_mode()
            except Exception:
                pass
            conn.save_config()
            saved = True
        except Exception:
            pass
    finally:
        try:
            conn.disconnect()
        except Exception:
            pass
        try:
            jump.close()
        except Exception:
            pass

    if apply_changes and not saved:
        time.sleep(20)
        conn2, jump2 = open_netmiko_via_jump(task.host.hostname, netmiko_type)
        try:
            conn2.send_command_timing("write memory", read_timeout=15, last_read=2.0)
            saved = True
        finally:
            try:
                conn2.disconnect()
            except Exception:
                pass
            try:
                jump2.close()
            except Exception:
                pass

    return Result(
        host=task.host,
        changed=True,
        result=f"APPLIED {len(cmds)} commands (NVRAM saved={saved})",
    )


def main():
    parser = argparse.ArgumentParser(description="Nornir MPLS L3VPN Zero-Touch Deployer")
    parser.add_argument("--apply", action="store_true", help="Push intended configs to live routers (default is dry-run drift check)")
    parser.add_argument("--host", type=str, default=None, help="Limit execution to a single device ID (e.g. core1)")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    print("[1/3] Validating Source-of-Truth & rendering Jinja2 templates...")
    render_all(project_root)

    print(f"[2/3] Initializing Nornir ({'APPLY' if args.apply else 'DRY-RUN DRIFT CHECK'} mode)...")
    nr = InitNornir(config_file=str(project_root / "config.yaml"))
    if args.host:
        nr = nr.filter(name=args.host)
        if not nr.inventory.hosts:
            print(f"[ERROR] Host '{args.host}' not found in inventory/hosts.yaml", file=sys.stderr)
            sys.exit(1)

    print(f"[3/3] Running against {len(nr.inventory.hosts)} device(s) via jump host {JUMP_HOST}...")
    agg = nr.run(task=deploy_device, rendered_dir=project_root / "rendered_configs", apply_changes=args.apply)

    failures = 0
    print("\n" + "=" * 70)
    for host, multi_res in agg.items():
        status = "FAIL" if multi_res.failed else "OK"
        if multi_res.failed:
            failures += 1
        print(f"[{status}] {host:<6} :: {multi_res.result}")
    print("=" * 70)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()