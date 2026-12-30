"""Read the local package manager's cached update candidates."""

import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path


_APT_ROW = re.compile(
    r"^(?P<name>[a-z0-9][a-z0-9.+:-]*)/(?P<repository>[A-Za-z0-9_.+,-]+)"
    r"\s+(?P<available>[A-Za-z0-9.+:~_-]+)\s+(?P<architecture>[a-z0-9-]+)"
    r"\s+\[upgradable from:\s*(?P<current>[A-Za-z0-9.+:~_-]+)\]"
)
_RPM_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9+_.-]*\.[A-Za-z0-9_]+")
_RPM_EVR = re.compile(r"(?:[0-9]+:)?[A-Za-z0-9][A-Za-z0-9.+_~^-]*-[A-Za-z0-9][A-Za-z0-9.+_~^-]*")
_RPM_REPO = re.compile(r"[A-Za-z0-9_.:+-]+")
_RPM_ARCH = re.compile(r"[A-Za-z0-9_]+")
_STALE_CACHE_SECONDS = 24 * 60 * 60


def _os_release():
    for path in (Path("/etc/os-release"), Path("/usr/lib/os-release")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        fields = {}
        for line in lines:
            key, separator, value = line.partition("=")
            if not separator or key not in {"ID", "ID_LIKE", "NAME", "PRETTY_NAME"}:
                continue
            try:
                fields[key] = " ".join(shlex.split(value, comments=False))
            except ValueError:
                continue
        return fields
    return {}


def _run(arguments, timeout=10):
    try:
        return subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "LC_ALL": "C", "COLUMNS": "512", "TERM": "dumb"},
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _latest_file_mtime(paths):
    latest = None
    for path in paths:
        try:
            if path.is_file():
                timestamp = path.stat().st_mtime
                latest = timestamp if latest is None else max(latest, timestamp)
        except OSError:
            continue
    return latest


def _apt_cache():
    lists = Path("/var/lib/apt/lists")
    index_mtime = _latest_file_mtime(lists.glob("*_Packages*"))
    if index_mtime is None:
        return None
    metadata_mtime = _latest_file_mtime(lists.glob("*_InRelease"))
    refresh_mtime = _latest_file_mtime((Path("/var/lib/apt/periodic/update-success-stamp"),))
    return max(time for time in (index_mtime, metadata_mtime, refresh_mtime) if time is not None)


def _dnf_cache():
    user_cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    roots = (Path("/var/cache/dnf"), Path("/var/cache/libdnf5"), user_cache / "dnf", user_cache / "libdnf5")
    candidates = (file for root in roots for file in root.glob("*/repodata/repomd.xml"))
    return _latest_file_mtime(candidates)


def _apt_packages(output):
    packages = []
    for line in output.splitlines():
        match = _APT_ROW.match(line.strip())
        if match:
            row = match.groupdict()
            row.pop("architecture")
            packages.append(row)
    return sorted(packages, key=lambda row: (row["name"], row["available"], row["repository"]))


def _dnf_candidates(output):
    candidates = {}
    pending_name = None
    for line in output.splitlines():
        if line.strip().lower().startswith("obsoleting packages"):
            break
        parts = line.split()
        if len(parts) == 1 and _RPM_NAME.fullmatch(parts[0]):
            pending_name = parts[0]
            continue
        if pending_name and len(parts) == 2 and line.startswith((" ", "\t")):
            parts.insert(0, pending_name)
        pending_name = None
        if len(parts) >= 3 and _RPM_NAME.fullmatch(parts[0]) and _RPM_EVR.fullmatch(parts[1]):
            name, available, repository = parts[:3]
        elif len(parts) >= 4 and _RPM_ARCH.fullmatch(parts[1]) and _RPM_EVR.fullmatch(parts[2]):
            name, available, repository = f"{parts[0]}.{parts[1]}", parts[2], parts[3]
        else:
            continue
        if _RPM_NAME.fullmatch(name) and _RPM_REPO.fullmatch(repository):
            candidates.setdefault((name, available, repository), None)
    return sorted(candidates)


def _installed_rpm_versions(output, names):
    versions = {}
    for line in output.splitlines():
        fields = line.split("\t")
        if len(fields) != 3:
            continue
        name, epoch, version = fields
        if name not in names or not _RPM_EVR.fullmatch(version):
            continue
        if epoch.isdecimal() and int(epoch):
            version = f"{epoch}:{version}"
        versions.setdefault(name, set()).add(version)
    return {name: ", ".join(sorted(installed)) for name, installed in versions.items()}


def _result(status, distro, message, packages=(), metadata_mtime=None):
    checked = time.time()
    age = max(0.0, checked - metadata_mtime) if metadata_mtime is not None else None
    if status == "ok" and age is not None and age >= _STALE_CACHE_SECONDS:
        message += " Önbellek 24 saatten eski olabilir."
    elif status == "ok" and age is None:
        message += " Önbellek yaşı doğrulanamadı."
    return {
        "status": status,
        "distro": distro,
        "message": message,
        "packages": list(packages),
        "checked_at": checked,
        "cache_age_seconds": age,
    }


def _query_apt(distro, apt):
    metadata_mtime = _apt_cache()
    command = _run([apt, "list", "--upgradable"])
    if command is None or command.returncode != 0:
        return _result("unavailable", distro, "APT paket listesi okunamadı.", metadata_mtime=metadata_mtime)
    packages = _apt_packages(command.stdout)
    if not packages and (metadata_mtime is None or "[upgradable from:" in command.stdout):
        return _result("unavailable", distro, "APT önbelleğinden sonuç doğrulanamadı.",
                       metadata_mtime=metadata_mtime)
    return _result("ok", distro, "Yerel APT önbelleği kontrol edildi.", packages, metadata_mtime)


def _query_dnf(distro, dnf, modern):
    metadata_mtime = _dnf_cache()
    plugin_flag = "--no-plugins" if modern else "--noplugins"
    subcommand = "check-upgrade" if modern else "check-update"
    command = _run([dnf, "--cacheonly", "--quiet", "--color=never", plugin_flag, subcommand])
    if command is None or command.returncode not in {0, 100}:
        return _result("unavailable", distro, "DNF önbelleğine erişilemedi veya sorgu başarısız oldu.",
                       metadata_mtime=metadata_mtime)
    candidates = _dnf_candidates(command.stdout)
    if not candidates and (command.returncode == 100 or metadata_mtime is None):
        return _result("unavailable", distro, "DNF önbelleğinden sonuç doğrulanamadı.",
                       metadata_mtime=metadata_mtime)

    versions = {}
    rpm = shutil.which("rpm")
    if candidates and rpm:
        query = _run([rpm, "-qa", "--queryformat", "%{NAME}.%{ARCH}\t%{EPOCH}\t%{VERSION}-%{RELEASE}\n"],
                     timeout=6)
        if query is not None and query.returncode == 0:
            versions = _installed_rpm_versions(query.stdout, {item[0] for item in candidates})
    packages = [
        {"name": name, "current": versions.get(name, "—"), "available": available, "repository": repository}
        for name, available, repository in candidates
    ]
    return _result("ok", distro, "Yerel DNF önbelleği kontrol edildi.", packages, metadata_mtime)


def query_updates():
    """Return update candidates and freshness. Package metadata is never refreshed here."""
    os_release = _os_release()
    distro = os_release.get("PRETTY_NAME") or os_release.get("NAME") or "Linux"
    distro = "".join(character for character in distro if character.isprintable())[:120]
    identifiers = {os_release.get("ID", ""), *os_release.get("ID_LIKE", "").split()}
    if identifiers & {"ubuntu", "debian"}:
        apt = shutil.which("apt")
        if apt:
            return _query_apt(distro, apt)
        return _result("unavailable", distro, "APT komutu bulunamadı.")
    if identifiers & {"almalinux", "rhel", "fedora", "centos", "rocky", "ol", "amzn"}:
        dnf5 = shutil.which("dnf5")
        dnf = dnf5 or shutil.which("dnf")
        if dnf:
            return _query_dnf(distro, dnf, bool(dnf5))
        return _result("unavailable", distro, "DNF komutu bulunamadı.")
    return _result("unsupported", distro, "Bu dağıtımda paket güncelleme sorgusu desteklenmiyor.")
