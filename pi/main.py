#!/usr/bin/env python3
"""Pokedex Pi health check. Run on the Pi: python3 main.py

Checks the things that break a Pi project before your code does:
power (under-voltage), heat, RAM, disk, Wi-Fi, and camera.
"""
import platform
import shutil
import subprocess


def run(cmd):
    """Run a command, return its output (stdout, else stderr) or why it failed."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return (r.stdout or r.stderr).strip()
    except FileNotFoundError:
        return f"n/a ({cmd[0]} not installed)"
    except subprocess.TimeoutExpired:
        return f"n/a ({cmd[0]} timed out)"


def model():
    try:
        with open("/proc/device-tree/model") as f:
            return f.read().rstrip("\x00")
    except OSError:
        return "unknown (not a Pi?)"


# vcgencmd get_throttled returns a bitmask. Low bits = happening now,
# bits 16+ = has happened since boot.
THROTTLE_FLAGS = {
    0: "under-voltage NOW",
    1: "CPU freq capped NOW",
    2: "throttled NOW",
    3: "soft temp limit NOW",
    16: "under-voltage since boot",
    17: "freq cap since boot",
    18: "throttling since boot",
    19: "soft temp limit since boot",
}


def power():
    raw = run(["vcgencmd", "get_throttled"])  # e.g. "throttled=0x50005"
    try:
        bits = int(raw.split("=")[1], 16)
    except (IndexError, ValueError):
        return raw
    hits = [msg for bit, msg in THROTTLE_FLAGS.items() if bits & (1 << bit)]
    return f"{raw} -> " + (", ".join(hits) if hits else "OK")


def memory():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, val = line.split(":", 1)
            info[key] = int(val.split()[0]) // 1024  # kB -> MB
    return (f"{info['MemAvailable']} MB free of {info['MemTotal']} MB, "
            f"swap {info.get('SwapTotal', 0)} MB")


def disk():
    total, _, free = shutil.disk_usage("/")
    return f"{free // 2**30} GB free of {total // 2**30} GB"


def wifi():
    out = run(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi", "list", "--rescan", "no"])
    for line in out.splitlines():
        if line.startswith("yes:"):
            return line.split(":", 1)[1]
    return out or "not connected"


def camera():
    return run(["rpicam-hello", "--list-cameras"]) or "no output"


def main():
    checks = [
        ("Model", model),
        ("OS", platform.platform),
        ("Python", platform.python_version),
        ("Temp", lambda: run(["vcgencmd", "measure_temp"])),
        ("Power", power),
        ("RAM", memory),
        ("Disk", disk),
        ("Wi-Fi", wifi),
        ("Camera", camera),
    ]
    for name, fn in checks:
        try:
            result = fn()
        except Exception as e:  # keep going so one failure doesn't hide the rest
            result = f"error: {e}"
        print(f"{name + ':':8} {result}")


if __name__ == "__main__":
    main()
