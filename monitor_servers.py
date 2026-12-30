"""Read-only remote snapshots from explicitly configured OpenSSH targets."""

from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import stat
import subprocess
import time


MAX_SERVERS = 12
MAX_CONFIG_BYTES = 32 * 1024
MAX_SNAPSHOT_BYTES = 16 * 1024
MAX_WORKERS = 4
CONNECT_TIMEOUT = 3
COMMAND_TIMEOUT = 5
METRICS = ("cpu", "ram", "disk", "gpu", "network")
METRIC_FIELDS = {
    "used_gib", "total_gib", "free_gib", "utilization_pct", "rx_mbps", "tx_mbps",
    "name", "model", "count", "cores", "threads", "architecture", "load", "usage",
    "usage_percent", "utilization", "utilization_percent", "percent", "fraction",
    "total", "used", "free", "available", "total_bytes", "used_bytes", "free_bytes",
    "available_bytes", "total_mib", "used_mib", "free_mib", "temperature", "temperature_c",
    "temp", "temp_c", "power", "power_w", "vram", "vram_mib", "interface", "speed",
    "link_mbps", "speed_mbps", "rx", "tx", "rx_mbps", "tx_mbps", "rx_bytes",
    "tx_bytes", "received", "sent", "read", "write", "read_mb_s", "write_mb_s",
    "read_mbps", "write_mbps", "mount", "filesystem", "device", "up",
}
USER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")
DNS_LABEL_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def _text(value, width):
    if not isinstance(value, str):
        return ""
    return "".join(character for character in value if character.isprintable()).strip()[:width]


def _json_object(entries):
    result = {}
    for key, value in entries:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _decode_json(document):
    return json.loads(document.decode("utf-8"), object_pairs_hook=_json_object)


def _config_path():
    configured = os.environ.get("XDG_CONFIG_HOME")
    directory = Path(configured) if configured else Path.home() / ".config"
    if not directory.is_absolute():
        directory = Path.home() / ".config"
    return directory / "ortaksistem-os-panel" / "servers.json"


def _result(status, message, servers=None):
    return {"status": status, "message": message, "servers": servers or []}


def _hostname(value):
    bracketed = value.startswith("[") and value.endswith("]")
    if bracketed:
        value = value[1:-1]
    if "%" in value:
        raise ValueError("IPv6 zones are unsupported")
    try:
        address = ipaddress.IPv6Address(value) if bracketed else ipaddress.ip_address(value)
        return str(address)
    except ValueError:
        if bracketed:
            raise ValueError("invalid IPv6 address") from None
        name = value[:-1] if value.endswith(".") else value
        if (
            name
            and len(name) <= 253
            and not all(char in "0123456789." for char in name)
            and all(DNS_LABEL_RE.fullmatch(label) for label in name.split("."))
        ):
            return value
        raise ValueError("invalid hostname") from None


def _server(entry):
    if not isinstance(entry, dict) or entry.keys() - {"label", "alias", "target", "port"}:
        raise ValueError("invalid entry")
    if "label" in entry and "alias" in entry:
        raise ValueError("ambiguous label")
    raw_target = entry.get("target")
    if not isinstance(raw_target, str) or len(raw_target) > 320:
        raise ValueError("invalid target")
    username, separator, host = raw_target.rpartition("@")
    if separator and not USER_RE.fullmatch(username):
        raise ValueError("invalid username")
    host = _hostname(host)
    port = entry.get("port", 22)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid port")
    target = f"{username}@{host}" if username else host
    label = _text(entry.get("label", entry.get("alias", target)), 48)
    if not label:
        raise ValueError("invalid display label")
    return {"label": label, "target": target, "username": username, "host": host, "port": port}


def _metric(value, depth=0):
    if value is None or type(value) is bool:
        return value
    if isinstance(value, (int, float)):
        return value if -1e30 <= value <= 1e30 and math.isfinite(value) else None
    if isinstance(value, str):
        return _text(value, 96) or None
    if depth < 2 and isinstance(value, dict):
        return {key: _metric(item, depth + 1) for key, item in value.items() if key in METRIC_FIELDS}
    if depth < 2 and isinstance(value, list):
        return [_metric(item, depth + 1) for item in value[:4]]
    return None


def _snapshot(payload):
    value = _decode_json(payload)
    if not isinstance(value, dict) or not any(key in value for key in METRICS):
        raise ValueError("unknown snapshot shape")
    name = _text(value.get("name"), 80)
    if not name:
        raise ValueError("missing snapshot name")
    return {"name": name, **{key: _metric(value.get(key)) for key in METRICS}}


def _ssh_args(ssh_path, server):
    args = [
        ssh_path, "-F", os.devnull, "-n", "-T",
        "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "UpdateHostKeys=no",
        "-o", "ClearAllForwardings=yes",
        "-o", "ForwardAgent=no",
        "-o", "ConnectionAttempts=1",
        "-o", f"ConnectTimeout={CONNECT_TIMEOUT}",
        "-p", str(server["port"]),
    ]
    if server["username"]:
        args.extend(("-l", server["username"]))
    args.extend(("--", server["host"], "os", "--snapshot"))
    return args


def _capture(args):
    deadline = time.monotonic() + COMMAND_TIMEOUT
    with subprocess.Popen(
        args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as process:
        try:
            payload = bytearray()
            with selectors.DefaultSelector() as reader:
                reader.register(process.stdout, selectors.EVENT_READ)
                while time.monotonic() < deadline:
                    if not reader.select(max(0, deadline - time.monotonic())):
                        break
                    block_size = min(4096, MAX_SNAPSHOT_BYTES - len(payload) + 1)
                    block = os.read(process.stdout.fileno(), block_size)
                    if not block:
                        if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                            raise OSError("ssh or remote command failed")
                        return bytes(payload)
                    payload.extend(block)
                    if len(payload) > MAX_SNAPSHOT_BYTES:
                        raise ValueError("snapshot too large")
            raise subprocess.TimeoutExpired(args[0], COMMAND_TIMEOUT)
        finally:
            if process.poll() is None:
                process.kill()


def _check_server(ssh_path, configured):
    row = {key: configured[key] for key in ("label", "target")}
    try:
        output = _capture(_ssh_args(ssh_path, configured))
    except subprocess.TimeoutExpired:
        return dict(row, status="unreachable", message="SSH zaman aşımı.", snapshot=None)
    except OSError:
        return dict(
            row, status="unreachable",
            message="SSH erişimini, kayıtlı sunucu anahtarını ve uzaktaki os komutunu kontrol edin.",
            snapshot=None,
        )
    except ValueError:
        return dict(row, status="invalid_snapshot", message="Ölçüm yanıtı çok büyük.", snapshot=None)

    try:
        snapshot = _snapshot(output)
    except (ValueError, RecursionError, OverflowError):
        return dict(row, status="invalid_snapshot", message="Ölçüm yanıtı geçersiz.", snapshot=None)
    return dict(row, status="ok", message="Ölçüm alındı.", snapshot=snapshot)


def query_servers():
    """Return bounded snapshots, retaining configuration order in the result."""

    try:
        descriptor = os.open(_config_path(), os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(descriptor, "rb") as config:
            if not stat.S_ISREG(os.fstat(config.fileno()).st_mode):
                return _result("error", "Sunucu yapılandırması normal bir dosya olmalı.")
            raw = config.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES:
            return _result("error", "Sunucu yapılandırması çok büyük.")
        entries = _decode_json(raw)
    except FileNotFoundError:
        return _result("empty", "Sunucu listesi yapılandırılmamış.")
    except (OSError, ValueError, RecursionError):
        return _result("error", "Sunucu yapılandırması okunamadı veya geçersiz.")

    if isinstance(entries, dict):
        entries = entries.get("servers")
    if not isinstance(entries, list) or len(entries) > MAX_SERVERS:
        return _result("error", f"Yapılandırma en fazla {MAX_SERVERS} sunucu içeren bir liste olmalı.")
    if not entries:
        return _result("empty", "Sunucu listesi boş.")
    try:
        servers = [_server(entry) for entry in entries]
    except ValueError:
        return _result("error", "Sunucu etiketi, SSH hedefi veya portu geçersiz.")

    ssh_path = shutil.which("ssh")
    if not ssh_path:
        return _result("unavailable", "OpenSSH istemcisi bulunamadı.")
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(servers))) as pool:
        pending = [pool.submit(_check_server, ssh_path, server) for server in servers]
        results = [future.result() for future in pending]
    reachable = sum(result["status"] == "ok" for result in results)
    return _result("ok", f"{len(results)} sunucudan {reachable} tanesi yanıt verdi.", results)
