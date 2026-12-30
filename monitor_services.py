"""Read systemd service, backup and pending reboot signals."""

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

from monitor_updates import _os_release


_DEFAULT_SERVICES = (
    ("ssh.service", "SSH"),
    ("sshd.service", "SSH"),
    ("NetworkManager.service", "Ağ yöneticisi"),
    ("systemd-networkd.service", "Ağ"),
    ("systemd-resolved.service", "DNS"),
    ("systemd-timesyncd.service", "Saat eşitleme"),
    ("chronyd.service", "Saat eşitleme"),
)
_UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:@-]{0,190}\.(?:service|timer)")
_STATES = {"active", "activating", "deactivating", "failed", "inactive", "maintenance", "reloading", "refreshing"}
_PROPERTIES = (
    "Id", "Names", "LoadState", "ActiveState", "SubState", "Result", "Unit",
    "Triggers", "LastTriggerUSec", "ExecMainCode", "ExecMainStatus", "ExecMainExitTimestamp",
)
_TIME = re.compile(r"(?:[A-Za-z]{3}\s+)?(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d+)?)\s+(?:UTC|GMT)")
_MAX_CONFIG_BYTES = 64 * 1024
_MAX_UNITS = 24
_DEFAULT_BACKUP_HOURS = 48


def _run(arguments):
    try:
        return subprocess.run(
            arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", errors="replace", env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
            timeout=6, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _config_path():
    base = os.getenv("XDG_CONFIG_HOME")
    return (Path(base) if base and Path(base).is_absolute() else Path.home() / ".config") / "ortaksistem-os-panel" / "services.json"


def _configured_units(items):
    if not isinstance(items, list):
        return [], True
    units = {}
    invalid = len(items) > _MAX_UNITS
    for item in items[:_MAX_UNITS]:
        entry = {"unit": item} if isinstance(item, str) else item
        if not isinstance(entry, dict) or not isinstance(entry.get("unit"), str) or not _UNIT.fullmatch(entry["unit"]):
            invalid = True
            continue
        unit = entry["unit"]
        raw_label = entry.get("label")
        label = "".join(char for char in raw_label if char.isprintable()).strip()[:60] if isinstance(raw_label, str) else ""
        hours = entry.get("max_age_hours", _DEFAULT_BACKUP_HOURS)
        if type(hours) not in {int, float} or not (1 <= hours <= 24 * 365):
            hours = _DEFAULT_BACKUP_HOURS
            invalid = True
        units.setdefault(unit, (unit, label or unit, timedelta(hours=hours)))
    return list(units.values()), invalid


def _configuration():
    defaults = [(unit, label, None) for unit, label in _DEFAULT_SERVICES]
    path = _config_path()
    try:
        if not path.is_file():
            return defaults, [], True, False
        with path.open("rb") as file:
            blob = file.read(_MAX_CONFIG_BYTES + 1)
        if len(blob) > _MAX_CONFIG_BYTES:
            return defaults, [], True, True
        config = json.loads(blob)
    except (OSError, ValueError, RecursionError):
        return defaults, [], True, True
    if not isinstance(config, dict):
        return defaults, [], True, True

    using_defaults = "services" not in config
    services, invalid_services = (defaults, False) if using_defaults else _configured_units(config["services"])
    backups, invalid_backups = _configured_units(config.get("backups", []))
    return services, backups, using_defaults, invalid_services or invalid_backups


def _query_units(systemctl, units):
    if not units:
        return {}
    result = _run([
        systemctl, "--system", "--no-pager", "--no-ask-password", "show", "--all",
        *(f"--property={name}" for name in _PROPERTIES), "--", *dict.fromkeys(units),
    ])
    if result is None:
        return {}
    found = {}
    for block in re.split(r"\n\s*\n", result.stdout.strip()):
        record = {}
        for line in block.splitlines():
            key, separator, value = line.partition("=")
            if separator and key in _PROPERTIES:
                record[key] = value
        for name in (record.get("Id", ""), *record.get("Names", "").split()):
            if _UNIT.fullmatch(name):
                found[name] = record
    return found


def _as_timestamp(value):
    result = _TIME.fullmatch(value.strip()) if value else None
    if result is None:
        return None
    try:
        return datetime.fromisoformat(result[1]).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _format_timestamp(value):
    return value.strftime("%d.%m.%Y %H:%M UTC")


def _service_state(record):
    if not record:
        return "unknown", "Birim durumu okunamadı."
    if record.get("LoadState") == "not-found":
        return "missing", "Birim bulunamadı."
    if record.get("LoadState") == "masked":
        return "inactive", "Birim maskeli."
    state = record.get("ActiveState", "")
    if state not in _STATES:
        return "unknown", "Birim durumu doğrulanamadı."
    detail = {
        "active": "Birim etkin.",
        "activating": "Birim başlatılıyor.",
        "deactivating": "Birim durduruluyor.",
        "failed": "systemd, birim hatası bildirdi.",
        "inactive": "Birim etkin değil.",
        "maintenance": "Birim bakım durumunda.",
        "reloading": "Birim yeniden yükleniyor.",
        "refreshing": "Birim yenileniyor.",
    }
    return state, detail[state]


def _timer_target(record):
    unit = record.get("Unit", "")
    if _UNIT.fullmatch(unit) and unit.endswith(".service"):
        return unit
    candidates = [name for name in record.get("Triggers", "").split()
                  if _UNIT.fullmatch(name) and name.endswith(".service")]
    return candidates[0] if len(candidates) == 1 else None


def _backup_service_state(record, latest_trigger, limit, now):
    state, detail = _service_state(record)
    if state in {"unknown", "missing", "failed"}:
        return state, detail
    in_progress = state == "activating" or (state == "active" and record.get("SubState") == "running")
    if in_progress:
        return "running", "Yedekleme servisi çalışıyor."
    if record.get("Result") not in {None, "", "success"}:
        return "failed", "systemd, son servis çalışmasında hata bildirdi."

    exited = _as_timestamp(record.get("ExecMainExitTimestamp"))
    if exited is None or exited > now or (latest_trigger is not None and exited < latest_trigger):
        return "unknown", "Son tetiklemeye ait servis çıkış kaydı doğrulanamadı."
    if record.get("Result") != "success" or record.get("ExecMainCode") not in {"1", "exited"} or record.get("ExecMainStatus") != "0":
        return "unknown", "Son servis çalışması için temiz çıkış doğrulanamadı."
    detail = f"Servis 0 koduyla çıktı — {_format_timestamp(exited)}."
    if now - exited > limit:
        return "stale", f"{detail} Beklenen süre aşıldı."
    return "ok", detail


def _backup_state(unit, records, limit, now):
    record = records.get(unit, {})
    if unit.endswith(".service"):
        return _backup_service_state(record, None, limit, now)
    timer_state, detail = _service_state(record)
    if timer_state in {"unknown", "missing", "failed"}:
        return timer_state, detail

    trigger = _as_timestamp(record.get("LastTriggerUSec"))
    target = _timer_target(record)
    if target:
        state, detail = _backup_service_state(records.get(target, {}), trigger, limit, now)
        if state in {"running", "failed", "stale"}:
            return state, detail
        if state == "ok" and trigger is not None and trigger <= now:
            if timer_state == "inactive":
                return "unknown", f"Zamanlayıcı etkin değil. {detail}"
            return state, detail
    if trigger is None or trigger > now:
        return "unknown", "Zamanlayıcı tetikleme kaydı doğrulanamadı."
    detail = f"Zamanlayıcı tetiklendi — {_format_timestamp(trigger)}. Servis sonucu doğrulanamadı."
    return ("stale" if now - trigger > limit else "unknown"), detail


def _item(unit, label, state, detail):
    return {"label": label, "unit": unit, "state": state, "detail": detail}


def query_services():
    """Read selected systemd unit states and observable backup scheduling evidence."""
    systemctl = shutil.which("systemctl")
    if not systemctl:
        return {"status": "unsupported", "message": "Bu makinede systemctl bulunamadı.",
                "services": [], "backups": []}

    expected, backups, using_defaults, invalid = _configuration()
    units = [unit for unit, _, _ in (*expected, *backups)]
    records = _query_units(systemctl, units)
    if units and not records:
        return {"status": "unavailable", "message": "systemd servis bilgileri okunamadı.",
                "services": [], "backups": []}

    linked = {_timer_target(records.get(unit, {})) for unit, _, _ in backups if unit.endswith(".timer")}
    records.update(_query_units(systemctl, sorted(name for name in linked if name and name not in records)))

    service_rows, seen = [], set()
    for unit, label, _ in expected:
        record = records.get(unit, {})
        actual = record.get("Id", unit)
        if using_defaults and (record.get("LoadState") != "loaded" or actual in seen):
            continue
        seen.add(actual)
        service_rows.append(_item(unit, label, *_service_state(record)))

    now = datetime.now(timezone.utc)
    backup_rows = [_item(unit, label, *_backup_state(unit, records, limit, now))
                   for unit, label, limit in backups]
    message = "systemd birimleri kontrol edildi."
    if not backups:
        message += " Yedekleme birimi tanımlı değil."
    if invalid:
        message += " Geçersiz servis ayarları atlandı."
    return {"status": "ok", "message": message, "services": service_rows, "backups": backup_rows}


def reboot_status():
    """Return the local reboot signal without writing the marker or restarting anything."""
    try:
        Path("/run/reboot-required").stat()
    except FileNotFoundError:
        pass
    except OSError:
        return {"status": "unknown", "message": "Yeniden başlatma işareti okunamadı."}
    else:
        return {"status": "required", "message": "Sistem yeniden başlatma işareti bildirdi."}

    os_release = _os_release()
    identifiers = {os_release.get("ID", ""), *os_release.get("ID_LIKE", "").split()}
    if identifiers & {"ubuntu", "debian"}:
        return {"status": "not-required", "message": "Sistem yeniden başlatma işareti bildirmedi."}
    if identifiers & {"almalinux", "rhel", "fedora", "centos", "rocky", "ol", "amzn"} and os.geteuid() != 0:
        dnf = shutil.which("dnf5") or shutil.which("dnf")
        standalone = shutil.which("needs-restarting")
        arguments = [dnf, "--cacheonly", "--quiet", "needs-restarting", "-r"] if dnf else (
            [standalone, "-r"] if standalone else None)
        if arguments:
            result = _run(arguments)
            if result is not None:
                lines = {line.strip().lower() for line in result.stdout.splitlines()}
                if result.returncode == 1 and "reboot is required to fully utilize these updates." in lines:
                    return {"status": "required", "message": "RPM paketleri yeniden başlatma gerektiriyor."}
                if result.returncode == 0 and "reboot should not be necessary." in lines:
                    return {"status": "not-required", "message": "RPM denetimi yeniden başlatma gereksinimi bildirmedi."}
    return {"status": "unknown", "message": "Yeniden başlatma gereksinimi doğrulanamadı."}
