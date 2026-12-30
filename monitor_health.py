"""Private local measurements and read-only Linux health checks."""

import json
import math
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import threading
import time
from pathlib import Path

INTERVAL = 30
RETENTION = 24 * 60 * 60
METRICS = ("cpu", "ram", "rx", "tx", "disk_read", "disk_write")
DATABASE = "health-history.sqlite3"
SMART_INTERVAL = 180
HWMON = Path("/sys/class/hwmon")


def _db_path():
    configured = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    state = configured if configured.is_absolute() else Path.home() / ".local/state"
    directory = state / "ortaksistem-monitor"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent = directory.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o022:
        raise PermissionError("The history state directory is not private")
    path = directory / DATABASE
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
            raise PermissionError("The history database is not a private owned file")
    finally:
        os.close(fd)
    return str(path)


def _database(path):
    connection = sqlite3.connect(path, timeout=0.15, check_same_thread=False)
    try:
        with connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS samples (timestamp INTEGER PRIMARY KEY, "
                "cpu REAL, ram REAL, rx REAL, tx REAL, disk_read REAL, disk_write REAL)"
            )
    except sqlite3.Error:
        connection.close()
        raise
    return connection


def _measurement(value, limit=None):
    if not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
        return None
    if limit is not None and value > limit:
        return None
    return float(value)


class HealthHistory:
    """Keep one anonymous sample per thirty seconds, for up to twenty-four hours."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last = None
        try:
            self._connection = _database(_db_path())
            self.persistent = True
        except (OSError, sqlite3.Error):
            self._connection = _database(":memory:")
            self.persistent = False

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        self.close()

    def close(self):
        with self._lock:
            if self._connection is not None:
                self._connection.close()
                self._connection = None

    def _memory_only(self):
        self._connection.close()
        self._connection = _database(":memory:")
        self.persistent = False

    def record(self, timestamp, *, cpu=None, ram=None, rx=None, tx=None, disk_read=None, disk_write=None):
        timestamp = _measurement(timestamp)
        if timestamp is None:
            return
        bucket = int(timestamp // INTERVAL) * INTERVAL
        values = (_measurement(cpu, 1), _measurement(ram, 1), _measurement(rx), _measurement(tx),
                  _measurement(disk_read), _measurement(disk_write))
        if all(value is None for value in values):
            return
        with self._lock:
            if self._connection is None or self._last == bucket:
                return
            try:
                self._save(bucket, values)
            except sqlite3.OperationalError as error:
                if self._busy(error):
                    return
                if not self.persistent:
                    raise
                self._memory_only()
                self._save(bucket, values)
            except sqlite3.Error:
                if not self.persistent:
                    raise
                self._memory_only()
                self._save(bucket, values)
            self._last = bucket

    @staticmethod
    def _busy(error):
        return "locked" in str(error).lower() or "busy" in str(error).lower()

    def _save(self, bucket, values):
        with self._connection:
            self._connection.execute("INSERT OR IGNORE INTO samples VALUES (?, ?, ?, ?, ?, ?, ?)",
                                     (bucket,) + values)
            self._connection.execute("DELETE FROM samples WHERE timestamp < ?", (bucket - RETENTION + INTERVAL,))

    def history(self, window_seconds, buckets=48):
        """Return oldest-to-newest bucket averages, with None for unmeasured metrics."""
        now = time.time()
        window = max(INTERVAL, min(int(window_seconds), RETENTION))
        buckets = max(1, min(int(buckets), RETENTION // INTERVAL))
        width = window / buckets
        start = now - window
        with self._lock:
            if self._connection is None:
                return []
            try:
                records = self._connection.execute(
                    "SELECT * FROM samples WHERE timestamp >= ? AND timestamp <= ? ORDER BY timestamp",
                    (math.floor(start / INTERVAL) * INTERVAL, now)
                ).fetchall()
            except sqlite3.OperationalError as error:
                if self._busy(error):
                    records = []
                elif self.persistent:
                    self._memory_only()
                    records = []
                else:
                    raise
            except sqlite3.Error:
                if not self.persistent:
                    raise
                self._memory_only()
                records = []
        totals = [[0.0] * len(METRICS) for _ in range(buckets)]
        counts = [[0] * len(METRICS) for _ in range(buckets)]
        for timestamp, *values in records:
            index = min(buckets - 1, max(0, int((timestamp - start) / width)))
            for metric, value in enumerate(values):
                if value is not None:
                    totals[index][metric] += value
                    counts[index][metric] += 1
        return [
            dict(timestamp=start + (index + 0.5) * width, **{
                name: totals[index][metric] / counts[index][metric] if counts[index][metric] else None
                for metric, name in enumerate(METRICS)
            })
            for index in range(buckets)
        ]


def _read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _label(value, maximum=55):
    return "".join(char for char in value if char.isprintable())[:maximum]


def _alert(level, subject, message):
    return dict(level=level, subject=subject, message=message)


def _pressure(fraction, subject, label):
    observed = _measurement(fraction, 1)
    if observed is None or observed < 0.85:
        return []
    threshold = 95 if observed >= 0.95 else 85
    return [_alert("critical" if threshold == 95 else "warning", subject,
                   f"{label}: %{observed * 100:.1f} (uyarı eşiği %{threshold}).")]


def _mounted_local_paths():
    paths = {"/": "/"}
    for line in _read(Path("/proc/self/mountinfo")).splitlines():
        before, sep, after = line.partition(" - ")
        mount, info = before.split(), after.split()
        if not sep or len(mount) < 5 or len(info) < 2:
            continue
        filesystem, device = info[:2]
        if not device.startswith("/dev/") or device.startswith("/dev/loop") or filesystem in {"squashfs", "iso9660"}:
            continue
        target = re.sub(r"\\([0-7]{3})", lambda item: chr(int(item.group(1), 8)), mount[4])
        key = mount[2]
        if key not in paths or len(target) < len(paths[key]):
            paths[key] = target
    return sorted(set(paths.values()), key=lambda path: (len(path), path))


def _disk_alerts():
    alerts = []
    filesystems = set()
    for path in _mounted_local_paths()[:48]:
        try:
            device = os.stat(path).st_dev
            if device in filesystems:
                continue
            usage = shutil.disk_usage(path)
        except OSError:
            continue
        filesystems.add(device)
        if usage.total:
            alerts.extend(_pressure(1 - usage.free / usage.total, "Disk " + _label(path, 43), "Doluluk"))
    return alerts


def _temperature(path):
    try:
        temperature = int(_read(path)) / 1000
        return temperature if -40 <= temperature <= 150 else None
    except ValueError:
        return None


def _usable_input(chip, base):
    return _read(chip / (base + "_enable")) != "0" and _read(chip / (base + "_fault")) not in {"1", "2"}


def _cpu_sensor_priority(driver, label):
    label = label.casefold()
    if driver in {"k10temp", "zenpower"}:
        return {"tdie": 0, "tctl": 1}.get(label, 2)
    if driver == "coretemp":
        return 0 if label.startswith("package id") else 2
    if driver in {"cpu_thermal", "x86_pkg_temp", "k8temp"}:
        return 2
    return None


def sensor_metrics():
    """Read valid hardware temperature and RPM channels without writing to sysfs."""
    fans, temperatures, cpu = [], [], []
    for chip in sorted(HWMON.glob("hwmon*"))[:64]:
        name = _label(_read(chip / "name")) or chip.name
        driver = name.lower().replace("-", "_")
        for path in sorted(chip.glob("temp[0-9]*_input"))[:32]:
            base = path.name.removesuffix("_input")
            value = _temperature(path)
            if value is None or not _usable_input(chip, base):
                continue
            label = _label(_read(chip / (base + "_label"))) or base
            if len(temperatures) < 128:
                temperatures.append(dict(label=_label(f"{name} / {label}"), celsius=value))
            priority = _cpu_sensor_priority(driver, label)
            if priority is not None:
                cpu.append((priority, -value))

        for path in sorted(chip.glob("fan[0-9]*_input"))[:32]:
            if len(fans) >= 64:
                break
            try:
                rpm = int(_read(path))
            except ValueError:
                continue
            base = path.name.removesuffix("_input")
            if not 0 <= rpm <= 100_000 or not _usable_input(chip, base):
                continue
            label = _label(_read(chip / (base + "_label"))) or base
            fans.append(dict(label=_label(f"{name} / {label}"), rpm=rpm))

    return dict(cpu_temperature=-min(cpu)[1] if cpu else None,
                fans=fans, temperatures=temperatures)


def _temperature_alerts():
    alerts = []
    have_sensor = False
    for chip in sorted(HWMON.glob("hwmon*"))[:64]:
        name = _read(chip / "name") or chip.name
        for path in sorted(chip.glob("temp[0-9]*_input"))[:32]:
            value = _temperature(path)
            base = path.name.removesuffix("_input")
            if value is None or not _usable_input(chip, base):
                continue
            have_sensor = True
            label = _read(chip / (base + "_label")) or base
            warning = _temperature(chip / (base + "_max"))
            critical = _temperature(chip / (base + "_crit"))
            warning = warning if warning and warning > 0 else (70 if name == "nvme" else 80)
            critical = critical if critical and critical > 0 else (85 if name == "nvme" else 95)
            warning = min(warning, critical)
            if value >= warning:
                threshold = critical if value >= critical else warning
                alerts.append(_alert("critical" if value >= critical else "warning",
                                     _label(f"Sıcaklık {name} / {label}"),
                                     f"{value:.1f} °C (uyarı eşiği {threshold:.1f} °C)."))
    if not have_sensor:
        for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*"))[:32]:
            value = _temperature(zone / "temp")
            if value is None:
                continue
            have_sensor = True
            if value >= 80:
                threshold = 95 if value >= 95 else 80
                name = _read(zone / "type") or zone.name
                alerts.append(_alert("critical" if value >= 95 else "warning", _label(f"Sıcaklık {name}"),
                                     f"{value:.1f} °C (uyarı eşiği {threshold} °C)."))
    if not have_sensor:
        alerts.append(_alert("info", "Sıcaklık", "Okunabilir sensör bulunamadı."))
    return alerts


def _smart_snapshot():
    command = shutil.which("smartctl")
    if not command:
        return [_alert("info", "SMART", "smartctl bulunamadı.")]
    alerts = []
    measured = 0
    for block in sorted(Path("/sys/block").glob("*"))[:96]:
        if not re.fullmatch(r"(nvme\d+n\d+|sd[a-z]+|hd[a-z]+)", block.name):
            continue
        device = Path("/dev") / block.name
        try:
            if not stat.S_ISBLK(device.stat().st_mode) or not os.access(device, os.R_OK):
                continue
        except OSError:
            continue
        options = [command, "--health", "--json"]
        if not block.name.startswith("nvme"):
            options.extend(("--nocheck", "standby"))
        try:
            result = subprocess.run([*options, str(device)], capture_output=True, text=True, errors="replace",
                                    timeout=3, check=False)
            health = json.loads(result.stdout).get("smart_status", {})
        except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
            continue
        passed = health.get("passed") if isinstance(health, dict) else None
        if not isinstance(passed, bool):
            continue
        measured += 1
        if not passed:
            alerts.append(_alert("critical", f"SMART {block.name}", "Aygıt sağlık kontrolünü geçemedi."))
    if not measured:
        return [_alert("info", "SMART", "Okunabilir sağlık sonucu bulunamadı.")]
    if not alerts:
        return [_alert("info", "SMART", f"{measured} aygıtın sağlık sorgusu geçti.")]
    return alerts


_smart_lock = threading.Lock()
_smart_state = dict(at=0.0, running=False, alerts=None)


def _refresh_smart():
    result = None
    try:
        result = _smart_snapshot()
    finally:
        with _smart_lock:
            _smart_state.update(at=time.monotonic(), running=False, alerts=result)


def _smart_alerts():
    with _smart_lock:
        alerts = _smart_state["alerts"]
        if not _smart_state["running"] and (not _smart_state["at"] or time.monotonic() - _smart_state["at"] >= SMART_INTERVAL):
            _smart_state["running"] = True
            try:
                threading.Thread(target=_refresh_smart, daemon=True, name="smart-health").start()
            except RuntimeError:
                _smart_state["running"] = False
        return list(alerts) if alerts is not None else [_alert("info", "SMART", "Sağlık sonucu bekleniyor.")]


def health_alerts(ram_fraction=None):
    """Return threshold alerts and honest availability notes. SMART runs in background."""
    alerts = _pressure(ram_fraction, "RAM", "Kullanım")
    alerts.extend(_disk_alerts())
    alerts.extend(_temperature_alerts())
    alerts.extend(_smart_alerts())
    priority = {"critical": 0, "warning": 1, "info": 2}
    return sorted(alerts, key=lambda item: (priority[item["level"]], item["subject"]))
