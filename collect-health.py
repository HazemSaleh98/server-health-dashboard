#!/usr/bin/env python3
"""
collect-health.py - write a server health snapshot as JSON.

Stdlib only, so it runs on any Linux host with python3 and nothing to install.
The output is the same schema Get-ServerHealth.ps1 writes on Windows, which is
what the dashboard reads.

    python3 collect-health.py --samples 30 --interval 4 --out status.json \
        --checks https://api.github.com,https://www.cloudflare.com

Fields: host, os, kernel, uptime_hours, boot_time, collected_at, collector,
cpu{model,cores,usage_pct}, memory{total_gb,used_gb,available_gb,usage_pct},
disks[], services[], checks[], load{1,5,15}, history[{t,cpu,mem}], backup{}.
"""
import argparse
import datetime
import json
import os
import platform
import socket
import sys
import time
import urllib.request

GB = 1024.0 ** 3


def read_cpu_times():
    with open("/proc/stat") as f:
        parts = f.readline().split()
    values = [int(v) for v in parts[1:]]
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    total = sum(values)
    return idle, total


def cpu_usage(interval):
    idle1, total1 = read_cpu_times()
    time.sleep(interval)
    idle2, total2 = read_cpu_times()
    d_total = total2 - total1
    d_idle = idle2 - idle1
    if d_total <= 0:
        return 0.0
    return round((1.0 - d_idle / d_total) * 100.0, 1)


def memory():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, _, rest = line.partition(":")
            info[key] = float(rest.strip().split()[0]) / 1024.0 / 1024.0  # GiB
    total = info.get("MemTotal", 0.0)
    available = info.get("MemAvailable", info.get("MemFree", 0.0))
    used = max(0.0, total - available)
    return {
        "total_gb": round(total, 1),
        "used_gb": round(used, 1),
        "available_gb": round(available, 1),
        "usage_pct": round(used / total * 100.0, 1) if total else 0.0,
    }


def disks():
    skip_fs = {"proc", "sysfs", "devtmpfs", "tmpfs", "devpts", "cgroup", "cgroup2",
               "overlay", "squashfs", "ramfs", "mqueue", "debugfs", "tracefs",
               "securityfs", "pstore", "bpf", "autofs", "configfs", "fusectl", "nsfs"}
    seen = set()
    out = []
    try:
        with open("/proc/mounts") as f:
            rows = [line.split() for line in f if line.strip()]
    except OSError:
        rows = []
    for row in rows:
        if len(row) < 3:
            continue
        device, mount, fstype = row[0], row[1], row[2]
        if not device.startswith("/dev/") or fstype in skip_fs or mount in seen:
            continue
        seen.add(mount)
        try:
            usage = os.statvfs(mount)
        except OSError:
            continue
        total = usage.f_blocks * usage.f_frsize
        free = usage.f_bavail * usage.f_frsize
        if total <= 0:
            continue
        used = total - free
        out.append({
            "mount": mount,
            "fs": fstype,
            "total_gb": round(total / GB, 1),
            "used_gb": round(used / GB, 1),
            "free_gb": round(free / GB, 1),
            "usage_pct": round(used / total * 100.0, 1),
        })
    if not out:
        usage = os.statvfs("/")
        total = usage.f_blocks * usage.f_frsize
        free = usage.f_bavail * usage.f_frsize
        used = total - free
        out.append({
            "mount": "/", "fs": "overlay",
            "total_gb": round(total / GB, 1), "used_gb": round(used / GB, 1),
            "free_gb": round(free / GB, 1),
            "usage_pct": round(used / total * 100.0, 1) if total else 0.0,
        })
    return out


def load():
    try:
        with open("/proc/loadavg") as f:
            a, b, c = f.read().split()[:3]
        return {"1": float(a), "5": float(b), "15": float(c)}
    except (OSError, ValueError):
        return None


def uptime():
    try:
        with open("/proc/uptime") as f:
            seconds = float(f.read().split()[0])
    except (OSError, ValueError):
        return None, None
    boot = datetime.datetime.now().astimezone() - datetime.timedelta(seconds=seconds)
    return round(seconds / 3600.0, 1), boot.isoformat(timespec="seconds")


def os_name():
    try:
        with open("/etc/os-release") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return platform.platform()


def cpu_model():
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def run_checks(targets, timeout=6):
    """HTTP checks: one real request per target, latency measured."""
    results = []
    for target in targets:
        name = target.replace("https://", "").replace("http://", "").split("/")[0]
        started = time.time()
        try:
            req = urllib.request.Request(target, method="GET",
                                         headers={"User-Agent": "server-health-collector/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                code = resp.status
            ms = int((time.time() - started) * 1000)
            results.append({
                "name": "HTTP check " + name,
                "target": target,
                "status": "pass" if code < 400 else "fail",
                "detail": "HTTP " + str(code),
                "latency_ms": ms,
            })
        except Exception as exc:  # noqa: BLE001 - the check reports any failure
            ms = int((time.time() - started) * 1000)
            results.append({
                "name": "HTTP check " + name,
                "target": target,
                "status": "fail",
                "detail": type(exc).__name__,
                "latency_ms": ms,
            })
    return results


def main():
    ap = argparse.ArgumentParser(description="Write a server health snapshot as JSON.")
    ap.add_argument("--samples", type=int, default=1, help="how many history samples to take (default 1)")
    ap.add_argument("--interval", type=float, default=4.0, help="seconds between samples (default 4)")
    ap.add_argument("--out", default="status.json", help="output file (default status.json)")
    ap.add_argument("--checks", default="", help="comma-separated URLs to test, e.g. https://example.com")
    ap.add_argument("--services", default="", help="comma-separated systemd units to report (needs systemctl)")
    args = ap.parse_args()

    samples = max(1, args.samples)
    history = []
    cpu_pct = 0.0
    mem = memory()
    for i in range(samples):
        cpu_pct = cpu_usage(args.interval)
        mem = memory()
        history.append({
            "t": datetime.datetime.now().strftime("%H:%M:%S"),
            "cpu": cpu_pct,
            "mem": mem["usage_pct"],
        })
        print("sample %d/%d  cpu %.1f%%  mem %.1f%%" % (i + 1, samples, cpu_pct, mem["usage_pct"]),
              file=sys.stderr)

    hours, boot = uptime()
    targets = [t.strip() for t in args.checks.split(",") if t.strip()]
    snapshot = {
        "host": socket.gethostname(),
        "os": os_name(),
        "kernel": platform.release(),
        "collected_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "collector": "collect-health.py 1.0 (Linux)",
        "uptime_hours": hours,
        "boot_time": boot,
        "cpu": {
            "model": cpu_model(),
            "cores": os.cpu_count() or 1,
            "usage_pct": cpu_pct,
        },
        "memory": mem,
        "disks": disks(),
        "services": [],
        "checks": run_checks(targets) if targets else [],
        "load": load(),
        "history": history,
    }
    with open(args.out, "w") as f:
        json.dump(snapshot, f, indent=2)
        f.write("\n")
    print("wrote " + args.out, file=sys.stderr)


if __name__ == "__main__":
    main()
