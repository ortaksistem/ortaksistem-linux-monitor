"""Local, anonymous support reports.

Version 1 JSON contains a UTC creation timestamp, an allowlisted numeric
snapshot, at most 24 hours of numeric history supplied by the caller, and issue
counts. CPU and RAM fractions are 0–1, memory/disk capacities are bytes, network
rates are Mbit/s, and disk transfer rates are MB/s. The CSV is a long table
(section,timestamp,metric,value) with the same numeric fields.
"""

import csv
import json
import math
import os
import stat
import tempfile
from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

HISTORY_FIELDS = {
    "cpu_fraction": "cpu",
    "ram_fraction": "ram",
    "network_rx_mbit_s": "rx",
    "network_tx_mbit_s": "tx",
    "disk_read_mb_s": "disk_read",
    "disk_write_mb_s": "disk_write",
}
MAX_HISTORY = 24 * 60 * 2
HISTORY_SECONDS = 24 * 60 * 60


def _number(value, minimum=0, maximum=1e20):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
        return None
    return value


def _dict(value):
    return value if isinstance(value, Mapping) else {}


def _first(*values, minimum=0, maximum=1e20):
    for value in values:
        observed = _number(value, minimum, maximum)
        if observed is not None:
            return observed
    return None


def _fields(value, *names):
    if isinstance(value, Mapping):
        return [value.get(name) for name in names]
    if isinstance(value, (list, tuple)):
        return list(value[:len(names)]) + [None] * max(0, len(names) - len(value))
    return [None] * len(names)


def _snapshot(data):
    data = _dict(data)
    loads = _dict(data.get("loads"))
    cpu = _dict(data.get("cpu"))
    ram = _dict(data.get("ram"))
    disk = _dict(data.get("disk"))
    network = _dict(data.get("network"))
    total, used, free = _fields(data.get("storage"), "total", "used", "free")
    used_ram = _first(data.get("ram_used"), data.get("ram_used_bytes"), ram.get("used_bytes"), ram.get("used"))
    total_ram = _first(data.get("ram"), data.get("ram_total_bytes"), ram.get("total_bytes"), ram.get("total"))
    gpu, vram_used, vram_total, temperature, power = _fields(
        data.get("gpu"), "utilization_percent", "used_mib", "total_mib", "temperature_c", "power_w"
    )
    load_minute, load_five, load_fifteen = _fields(data.get("load"), "one", "five", "fifteen")
    return {
        "cpu_fraction": _first(loads.get("cpu"), data.get("cpu_fraction"), data.get("cpu"), cpu.get("fraction"), maximum=1),
        "ram_fraction": _first(data.get("ram_fraction"), ram.get("fraction"),
                               used_ram / total_ram if used_ram is not None and total_ram else None, maximum=1),
        "ram_total_bytes": total_ram,
        "ram_used_bytes": used_ram,
        "ram_cache_bytes": _first(data.get("cache"), data.get("ram_cache_bytes")),
        "swap_total_bytes": _first(data.get("swap"), data.get("swap_total_bytes")),
        "swap_used_bytes": _first(data.get("swap_used"), data.get("swap_used_bytes")),
        "disk_total_bytes": _first(total, data.get("disk_total_bytes"), disk.get("total_bytes"), disk.get("total")),
        "disk_used_bytes": _first(used, data.get("disk_used_bytes"), disk.get("used_bytes"), disk.get("used")),
        "disk_free_bytes": _first(free, data.get("disk_free_bytes"), disk.get("free_bytes"), disk.get("free")),
        "disk_read_mb_s": _first(data.get("disk_read"), data.get("disk_read_mb_s"), disk.get("read_mb_s")),
        "disk_write_mb_s": _first(data.get("disk_write"), data.get("disk_write_mb_s"), disk.get("write_mb_s")),
        "network_rx_mbit_s": _first(data.get("received"), data.get("rx"), network.get("rx_mbps")),
        "network_tx_mbit_s": _first(data.get("sent"), data.get("tx"), network.get("tx_mbps")),
        "network_link_mbit_s": _first(data.get("speed"), network.get("link_mbps")),
        "gpu_percent": _first(gpu, _dict(data.get("gpu")).get("usage_percent"), maximum=100),
        "gpu_vram_used_mib": _number(vram_used),
        "gpu_vram_total_mib": _number(vram_total),
        "gpu_temperature_c": _number(temperature, minimum=-100, maximum=250),
        "gpu_power_w": _number(power),
        "uptime_seconds": _first(data.get("uptime"), data.get("uptime_seconds")),
        "load_1min": _number(load_minute),
        "load_5min": _number(load_five),
        "load_15min": _number(load_fifteen),
    }


def _history(history, end):
    rows = []
    if not isinstance(history, (list, tuple)):
        return rows
    for item in history[-MAX_HISTORY:]:
        data = _dict(item)
        timestamp = _number(data.get("timestamp"), maximum=253402300799)
        if timestamp is not None and end - HISTORY_SECONDS <= timestamp <= end:
            rows.append({
                "timestamp": timestamp,
                **{name: _number(data.get(key), maximum=1 if key in ("cpu", "ram") else 1e20)
                   for name, key in HISTORY_FIELDS.items()},
            })
    return rows


def _records(data, *names):
    if isinstance(data, (list, tuple)):
        return data
    if isinstance(data, Mapping):
        for name in names:
            rows = data.get(name)
            if isinstance(rows, (list, tuple)):
                return rows
    return None


def _summary(alerts, updates, services):
    alarms = _records(alerts, "alerts")
    alarm_counts = Counter()
    for item in alarms or ():
        status = _dict(item).get("level")
        if status in ("critical", "warning", "info"):
            alarm_counts[status] += 1
    update_data = _dict(updates)
    packages = _records(updates, "packages")
    list_known = packages is not None and update_data.get("status", "ok") == "ok"
    units = _records(services, "services", "units")
    states = Counter()
    for record in units or ():
        unit = _dict(record)
        status = unit.get("active_state", unit.get("active", unit.get("state", unit.get("status"))))
        if status in ("active", "running"):
            states["active"] += 1
        elif status in ("inactive", "dead", "stopped"):
            states["inactive"] += 1
        elif status == "failed":
            states["failed"] += 1
        else:
            states["other"] += 1
    return {
        **{f"health_{level}": alarm_counts[level] if alarms is not None else None
           for level in ("critical", "warning", "info")},
        "updates_available": len(packages) if list_known else None,
        "services_observed": len(units) if units is not None else None,
        **{f"services_{key}": states[key] if units is not None else None
           for key in ("active", "inactive", "failed", "other")},
    }


def _directory():
    default = Path.home() / ".local/state"
    state = Path(os.environ.get("XDG_STATE_HOME") or default)
    if not state.is_absolute():
        state = default
    product = state / "ortaksistem-monitor"
    directory = product / "reports"
    user = os.geteuid() if hasattr(os, "geteuid") else None
    for folder in (product, directory):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = folder.lstat()
        if not stat.S_ISDIR(info.st_mode) or (user is not None and (info.st_uid != user or info.st_mode & 0o022)):
            raise PermissionError("Rapor dizini güvenli değil.")
    return directory


def _utc(timestamp):
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _write_csv(stream, report):
    output = csv.writer(stream)
    output.writerow(("section", "timestamp", "metric", "value"))
    for section in ("snapshot", "summary"):
        output.writerows((section, report["created_at_utc"], key, value)
                         for key, value in report[section].items() if value is not None)
    for row in report["history"]:
        timestamp = _utc(row["timestamp"])
        output.writerows(("history", timestamp, key, value)
                         for key, value in row.items() if key != "timestamp" and value is not None)


def export_report(snapshot, history, alerts, updates, services, kind="json"):
    """Atomically write an anonymous support report locally and return its path."""
    if kind not in ("json", "csv"):
        raise ValueError("Rapor biçimi json veya csv olmalı.")
    now = datetime.now(timezone.utc)
    report = {
        "schema_version": 1,
        "created_at_utc": now.isoformat().replace("+00:00", "Z"),
        "snapshot": _snapshot(snapshot),
        "history": _history(history, now.timestamp()),
        "summary": _summary(alerts, updates, services),
    }
    directory = _directory()
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    target = directory / f"destek-{stamp}-{uuid4().hex[:8]}.{kind}"
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=directory,
                                         prefix=".destek-", delete=False) as stream:
            temp = Path(stream.name)
            if kind == "json":
                json.dump(report, stream, ensure_ascii=False, allow_nan=False, indent=2)
                stream.write("\n")
            else:
                _write_csv(stream, report)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, target)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return target
