"""Unraid state readers — parse emhttp ini files from a read-only mount.

Map /var/local/emhttp -> /unraid (read-only) on the container for parity and
disk-space monitoring. Everything degrades gracefully if the mount is absent.
"""
import os
import re

STATE_DIR = os.environ.get("UNRAID_STATE_DIR", "/unraid")


def available() -> bool:
    return os.path.isfile(os.path.join(STATE_DIR, "var.ini"))


def _parse_ini(path: str) -> dict:
    """Flat or sectioned emhttp ini -> dict (sections become nested dicts)."""
    out: dict = {}
    section = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                m = re.match(r'^\["?(.+?)"?\]$', line)
                if m:
                    section = out.setdefault(m.group(1), {})
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    v = v.strip().strip('"')
                    (section if section is not None else out)[k.strip()] = v
    except OSError:
        return {}
    return out


def parity_status() -> dict | None:
    """{running, pos, size, errors, last_sync_ts, last_duration}"""
    var = _parse_ini(os.path.join(STATE_DIR, "var.ini"))
    if not var:
        return None
    def num(k, d=0):
        try:
            return int(float(var.get(k, d)))
        except (TypeError, ValueError):
            return d
    return {
        "running": num("mdResync") > 0,
        "pos": num("mdResyncPos"),
        "size": num("mdResyncSize") or num("mdResync"),
        "errors": num("sbSyncErrs"),
        "last_sync_ts": num("sbSynced2") or num("sbSynced"),
    }


def disks() -> list[dict]:
    """[{name, free_bytes, size_bytes, free_pct}] for array disks + cache pools."""
    data = _parse_ini(os.path.join(STATE_DIR, "disks.ini"))
    out = []
    for name, d in data.items():
        if not isinstance(d, dict):
            continue
        try:
            size = int(d.get("fsSize", 0) or 0) * 1024   # KiB -> bytes
            free = int(d.get("fsFree", 0) or 0) * 1024
        except (TypeError, ValueError):
            continue
        if size <= 0:
            continue
        dtype = d.get("type", "")
        if d.get("name", name).startswith(("parity", "flash")) or dtype == "Parity":
            continue
        out.append({
            "name": d.get("name", name),
            "size_bytes": size, "free_bytes": free,
            "free_pct": round(free / size * 100, 1),
        })
    return out
