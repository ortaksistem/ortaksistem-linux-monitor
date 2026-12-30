"""Read-only supplemental pages and local report actions for the panel."""

import math
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Lock
from textwrap import wrap


GIB = 1024 ** 3
TITLES = {
    4: "Sağlık ve Uyarılar",
    5: "Kaynak Geçmişi",
    6: "Sunucular",
    7: "Paket Güncellemeleri",
    8: "Servisler ve Yedekler",
    9: "Yerel Rapor",
}
PENDING = "Ölçüm bekleniyor."


def _optional(module, function):
    try:
        return getattr(import_module(module), function)
    except (ImportError, AttributeError):
        return None


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _rows(value):
    return value if isinstance(value, (tuple, list)) else ()


def _text(value, width=160):
    if not isinstance(value, (str, int, float, os.PathLike)):
        return ""
    return "".join(character for character in str(value) if character.isprintable())[:width]


def _number(value):
    if isinstance(value, (float, int)) and not isinstance(value, bool):
        if -1e30 <= value <= 1e30 and math.isfinite(value):
            return float(value)
    return None


def _display(value, unit="", digits=1):
    value = _number(value)
    return "—" if value is None else f"{value:.{digits}f}{unit}"


def _ratio(numerator, denominator):
    numerator, denominator = _number(numerator), _number(denominator)
    if numerator is not None and numerator >= 0 and denominator is not None and denominator > 0:
        return numerator / denominator
    return None


def _units(value, divisor):
    value = _number(value)
    return value / divisor if value is not None else None


def _measurements(data):
    return {
        "cpu": _number(_mapping(data.get("loads")).get("cpu")),
        "ram": _ratio(data.get("ram_used"), data.get("ram")),
        "rx": _number(data.get("received")),
        "tx": _number(data.get("sent")),
        "disk_read": _number(data.get("disk_read")),
        "disk_write": _number(data.get("disk_write")),
    }


def _snapshot(data):
    storage = data.get("storage")
    return {
        "name": _text(data.get("name") or data.get("host") or socket.gethostname(), 80),
        "loads": {"cpu": _number(_mapping(data.get("loads")).get("cpu"))},
        "storage": {key: _number(getattr(storage, key, None)) for key in ("total", "used", "free")},
        "gpu": tuple(_number(item) for item in _rows(data.get("gpu"))[:5]),
        "load": tuple(_number(item) for item in _rows(data.get("load"))[:3]),
        **{key: _number(data.get(key)) for key in (
            "ram", "ram_used", "cache", "swap", "swap_used", "disk_read", "disk_write",
            "received", "sent", "speed", "uptime",
        )},
    }


def _query(module, function):
    operation = _optional(module, function)
    if operation is None:
        return {"status": "unavailable", "message": "Bu panel verisi kullanılamıyor."}
    return _mapping(operation())


def _services():
    result = _query("monitor_services", "query_services")
    reboot = _query("monitor_services", "reboot_status")
    return {**result, "reboot": reboot}


def _reboot_required(data):
    state = _mapping(data).get("status")
    if state == "required":
        return True
    if state == "not-required":
        return False
    return _mapping(data).get("required")


def _age(value):
    value = _number(value)
    if value is None or value < 0:
        return "yaşı bilinmiyor"
    if value < 60:
        return f"{int(value)} sn önce"
    if value < 3600:
        return f"{int(value / 60)} dk önce"
    return f"{value / 3600:.1f} sa önce"


def _meta_cache(updates):
    age = _number(updates.get("cache_age_seconds"))
    suffix = " [eski]" if age is not None and age >= 86400 else ""
    return "Paket listesi " + _age(age) + suffix


def _chart(values, width, maximum=None):
    values = values[-width:]
    measured = [value for value in values if value is not None and value >= 0]
    if not measured:
        return "." * len(values), None
    peak = max(measured)
    scale = maximum or peak or 1
    glyphs = "_-:=+*#@"
    graph = "".join(
        "." if value is None or value < 0 else glyphs[min(len(glyphs) - 1, int(value / scale * (len(glyphs) - 1)))]
        for value in values
    )
    return graph, peak


class Features:
    def __init__(self):
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="os-panel")
        self._pending = {}
        self._next = {}
        self._results = {}
        self._history_lock = Lock()
        self._history = None
        self._closed = False
        self._report_message = ""

    def _store(self):
        with self._history_lock:
            if self._closed:
                return None
            if self._history is None:
                history = _optional("monitor_health", "HealthHistory")
                if history is not None:
                    self._history = history()
            return self._history

    def _record(self, measurements):
        store = self._store()
        if store is not None:
            store.record(time.time(), **measurements)

    def _read_history(self):
        store = self._store()
        if store is None:
            return {"status": "unavailable"}
        return {
            "status": "ok",
            "short": store.history(60 * 60),
            "long": store.history(24 * 60 * 60),
            "persistent": getattr(store, "persistent", False),
        }

    @staticmethod
    def _alerts(ram):
        operation = _optional("monitor_health", "health_alerts")
        return {"alerts": _rows(operation(ram))} if operation else {"status": "unavailable"}

    def _queue(self, key, interval, operation, *args):
        now = time.monotonic()
        if self._closed or key in self._pending or now < self._next.get(key, 0):
            return False
        self._pending[key] = self._executor.submit(operation, *args)
        self._next[key] = now + interval
        return True

    def _collect(self):
        completed = [key for key, future in self._pending.items() if future.done()]
        for key in completed:
            future = self._pending.pop(key)
            try:
                result = future.result()
            except Exception:
                result = {"status": "error", "message": "Yerel işlem tamamlanamadı."}
            if key != "record":
                self._results[key] = result

    def tick(self, data, page):
        self._collect()
        metrics = _measurements(data)
        if any(value is not None for value in metrics.values()):
            self._queue("record", 30, self._record, metrics)
        self._queue("health", 30, self._alerts, metrics["ram"])
        self._queue("updates", 240, _query, "monitor_updates", "query_updates")
        if page in (5, 9):
            self._queue("history", 30, self._read_history)
        if page == 6:
            self._queue("servers", 45, _query, "monitor_servers", "query_servers")
        self._queue("services", 45, _services)

    def notice(self):
        self._collect()
        warnings = sum(
            _mapping(item).get("level") in {"warning", "critical"}
            for item in _rows(_mapping(self._results.get("health")).get("alerts"))
        )
        updates = _mapping(self._results.get("updates"))
        packages = len(_rows(updates.get("packages")))
        notes = []
        if warnings:
            notes.append(f"{warnings} sağlık uyarısı")
        if packages:
            age = _number(updates.get("cache_age_seconds"))
            notes.append(f"{packages} paket" + (" (eski liste)" if age is not None and age >= 86400 else ""))
        if _reboot_required(_mapping(self._results.get("services")).get("reboot")) is True:
            notes.append("Yeniden başlatma gerekli")
        return " | ".join(notes)

    def _export(self, snapshot, kind, health, updates, services):
        operation = _optional("monitor_report", "export_report")
        if operation is None:
            return {"status": "unavailable", "message": "Yerel rapor modülü kullanılamıyor."}
        store = self._store()
        history = store.history(24 * 60 * 60, buckets=96) if store is not None else []
        return operation(snapshot, history, health.get("alerts"), updates, services, kind=kind)

    def export(self, data, kind="json"):
        self._collect()
        kind = kind.lower() if isinstance(kind, str) else ""
        if kind not in {"json", "csv"}:
            return "Rapor biçimi JSON veya CSV olmalı."
        queued = self._queue(
            "report", 0, self._export, _snapshot(data), kind,
            _mapping(self._results.get("health")),
            _mapping(self._results.get("updates")),
            _mapping(self._results.get("services")),
        )
        if queued:
            self._results.pop("report", None)
            self._report_message = f"{kind.upper()} raporu hazırlanıyor."
        return self._report_message if queued else "Bir rapor işlemi zaten sürüyor."

    def close(self):
        with self._history_lock:
            if self._closed:
                return
            self._closed = True
            store = self._history
        self._executor.shutdown(wait=False, cancel_futures=True)
        if store is not None:
            store.close()

    def _health_lines(self, data):
        status = _mapping(self._results.get("health"))
        temperatures = _rows(_mapping(data.get("sensors")).get("temperatures"))
        fans = _rows(_mapping(data.get("sensors")).get("fans"))
        gpu_fan = _number(data.get("gpu_fan"))
        lines = [("SENSÖRLER   /   SICAKLIK VE FAN", "cyan")]
        for sensor in temperatures[:12]:
            mapping = _mapping(sensor)
            value = _number(mapping.get("celsius"))
            if value is None:
                continue
            level = "pink" if value >= 90 else "yellow" if value >= 75 else "green"
            width = min(20, max(0, round(value / 5)))
            lines.append((f"{_text(mapping.get('label'), 26):<26} {value:5.1f} °C  {'█'*width}{'─'*(20-width)}", level))
        for sensor in fans[:12]:
            mapping = _mapping(sensor)
            rpm = _number(mapping.get("rpm"))
            if rpm is not None:
                lines.append((f"{_text(mapping.get('label'), 26):<26} {rpm:5.0f} RPM", "cyan"))
        if not fans:
            lines.append(("Anakart fanı RPM           Ölçüm yok", "white"))
        lines.append((f"GPU fanı                   {_display(gpu_fan, '%', 0) if gpu_fan is not None else 'Ölçüm yok'}", "pink"))
        lines.extend((("", "white"), ("SAĞLIK UYARILARI", "cyan")))
        if "alerts" not in status:
            lines.append((_text(status.get("message")) or "Sağlık ölçümü bekleniyor veya erişilemiyor.", "yellow"))
        elif not _rows(status.get("alerts")):
            lines.append(("Ölçülen alanlarda eşik uyarısı yok.", "green"))
        for alert in _rows(status.get("alerts")):
            alert = _mapping(alert)
            level = alert.get("level")
            prefix = {"critical": "KRİTİK", "warning": "UYARI"}.get(level, "BİLGİ")
            text = f"{prefix:<7} {_text(alert.get('subject'), 36)}  |  {_text(alert.get('message'))}"
            lines.append((text, "pink" if level == "critical" else "yellow" if level == "warning" else "white"))
        return lines or [("Ölçülen alanlarda eşik uyarısı yok.", "green")]

    def _history_lines(self, width):
        history = _mapping(self._results.get("history"))
        if history.get("status") != "ok":
            return [("Kaynak geçmişi henüz hazır değil.", "yellow")]
        lines = [(("Yerel geçmiş" if history.get("persistent") else "Geçmiş yalnız bu oturumda tutuluyor.") +
                  " | Nokta: ölçüm yok", "white")]
        metrics = (
            ("cpu", "CPU", 1, "%"),
            ("ram", "RAM", 1, "%"),
            ("rx", "Ağ RX", None, " Mbit/s"),
            ("tx", "Ağ TX", None, " Mbit/s"),
            ("disk_read", "Disk oku", None, " MB/s"),
            ("disk_write", "Disk yaz", None, " MB/s"),
        )
        for key, label in (("short", "Son 1 saat"), ("long", "Son 24 saat")):
            entries = _rows(history.get(key))
            lines.append(("", "white"))
            lines.append((label, "cyan"))
            graph_width = max(8, min(width - 31, 70))
            for metric, title, scale, unit in metrics:
                values = [_number(_mapping(row).get(metric)) for row in entries]
                graph, peak = _chart(values, graph_width, scale)
                if peak is not None and scale == 1:
                    peak *= 100
                lines.append((f"{title:<9} {graph:<{graph_width}} Tepe {_display(peak, unit)}", "white"))
        return lines

    def _servers_lines(self, width):
        value = _mapping(self._results.get("servers"))
        lines = [(_text(value.get("message")) or PENDING, "cyan")]
        for entry in _rows(value.get("servers")):
            entry = _mapping(entry)
            label = _text(entry.get("label"), 48)
            target = _text(entry.get("target"), 90)
            snapshot = _mapping(entry.get("snapshot"))
            ready = entry.get("status") == "ok"
            name = _text(snapshot.get("name"), 48)
            heading = f"{label}  |  {target}" + (f"  |  {name}" if name and name != label else "")
            lines.append((heading, "green" if ready else "yellow"))
            if not ready:
                lines.append(("  " + (_text(entry.get("message")) or "Ölçüm yok."), "white"))
                continue
            ram, disk, gpu, network = (_mapping(snapshot.get(key)) for key in ("ram", "disk", "gpu", "network"))
            usage = (
                f"CPU {_display(snapshot.get('cpu'), '%')} | RAM {_display(ram.get('used_gib'))}/{_display(ram.get('total_gib'), ' GiB')}"
                f" | Disk {_display(disk.get('used_gib'))}/{_display(disk.get('total_gib'), ' GiB')}"
            )
            rates = (
                f"GPU {_display(gpu.get('utilization_pct'), '%')} | "
                f"Ağ RX {_display(network.get('rx_mbps'))} / TX {_display(network.get('tx_mbps'), ' Mbit/s')}"
            )
            if width >= 125:
                lines.append((f"  {usage} | {rates}", "white"))
            else:
                lines.extend(((f"  {usage}", "white"), (f"  {rates}", "white")))
        return lines

    def _updates_lines(self, width):
        value = _mapping(self._results.get("updates"))
        if not value:
            return [(PENDING, "cyan")]
        packages = _rows(value.get("packages"))
        distro = _text(value.get("distro"), 48)
        heading = _text(value.get("message"))
        lines = [(" | ".join(field for field in (distro, heading) if field), "cyan")]
        cache = _number(value.get("cache_age_seconds"))
        lines.append((_meta_cache(value) if value.get("status") == "ok" or cache is not None else
                      "Paket önbelleği bilgisi yok.", "yellow" if cache is None or cache >= 86400 else "white"))
        if value.get("status") == "ok":
            count = len(packages)
            lines.append((f"{count} paketin kullanılabilir sürümü var." if count else
                          "Okunan paket listesinde bekleyen güncelleme yok.", "yellow" if count else "green"))
        if not packages:
            return lines

        package_rows = []
        for package in packages:
            package = _mapping(package)
            package_rows.append((
                _text(package.get("name"), 55),
                _text(package.get("current"), 45) or "—",
                _text(package.get("available"), 45) or "—",
                _text(package.get("repository"), 32),
            ))
        name_width = 36 if width >= 112 else 0
        prefix_width = name_width + 1 if name_width else 2
        separator = " → "
        budget = width - prefix_width - len(separator)
        longest_current = max(len(current) for _, current, _, _ in package_rows)
        longest_latest = max(len(latest) for _, _, latest, _ in package_rows)
        current_width = min(longest_current, max(budget // 2, budget - longest_latest))
        latest_width = min(longest_latest, budget - current_width)
        for name, current, latest, repository in package_rows:
            separate_name = not name_width or len(name) > name_width
            if separate_name:
                lines.append((name, "cyan"))
            prefix = " " * prefix_width if separate_name else f"{name:<{name_width}} "
            if len(current) > current_width:
                current = current[:current_width - 1] + "…"
            if len(latest) > latest_width:
                latest = latest[:latest_width - 1] + "…"
            versions = [(prefix, "white"), (current, "blue"),
                        (" " * (current_width - len(current)) + separator, "white"), (latest, "green")]
            if repository:
                suffix = " " * (latest_width - len(latest)) + f"  |  {repository}"
                if sum(len(text) for text, _ in versions) + len(suffix) <= width:
                    versions.append((suffix, "white"))
                    repository = ""
            lines.append((versions, None))
            if repository:
                lines.append((" " * prefix_width + repository, "white"))
        return lines

    def _services_lines(self):
        value = _mapping(self._results.get("services"))
        if not value:
            return [(PENDING, "cyan")]
        reboot = _mapping(value.get("reboot"))
        required = _reboot_required(reboot)
        lines = [(
            "Yeniden başlatma gerekli." if required is True else
            "Yeniden başlatma uyarısı yok." if required is False else
            (_text(reboot.get("message")) or "Yeniden başlatma durumu bilinmiyor."),
            "yellow" if required is True else "white",
        )]
        if value.get("message"):
            lines.append((_text(value.get("message")), "white"))
        for title, keys in (("Servisler", ("services", "units")), ("Yedekler", ("backups", "backup"))):
            entries = next((value[key] for key in keys if key in value), [])
            if isinstance(entries, dict):
                entries = entries.get("items", entries.get("entries", [entries] if entries else []))
            lines.append((title, "cyan"))
            for item in _rows(entries):
                item = _mapping(item)
                name = _text(item.get("label") or item.get("name") or item.get("unit") or item.get("path"), 60)
                state = _text(item.get("state") or item.get("status") or item.get("active"), 28)
                detail = _text(item.get("message") or item.get("detail") or item.get("last_seen"), 110)
                line = "  " + " | ".join(field for field in (name, state, detail) if field)
                lines.append((line, "yellow" if state.lower() in {"failed", "stale", "missing"} else "white"))
            if not entries:
                lines.append(("  Erişilebilir kayıt yok.", "white"))
        return lines

    def _report_lines(self, data):
        snapshot = _snapshot(data)
        health = _mapping(self._results.get("health"))
        updates = _mapping(self._results.get("updates"))
        services = _mapping(self._results.get("services"))
        lines = [
            (f"Yerel sistem: {snapshot['name']}", "cyan"),
            ("E: JSON oluştur    C: CSV oluştur", "green"),
            ("Ölçüm geçmişi ve erişilebilen yerel durumlar rapora eklenir.", "white"),
            ("Uzak sunucu kayıtları rapora aktarılmaz.", "white"),
            ("", "white"),
            (f"Sağlık kayıtları: {len(_rows(health.get('alerts')))}    Paket adayları: {len(_rows(updates.get('packages')))} "
             f"   Servis verisi: {'var' if services else 'bekleniyor'}", "white"),
        ]
        output = self._results.get("report")
        if output is None and self._report_message:
            lines.append((self._report_message, "cyan"))
        elif output is not None:
            report = _mapping(output)
            path = _text(report.get("path") or report.get("file") or output, 400)
            if path:
                lines.append(("Kaydedildi: " + path, "green"))
            else:
                lines.append((_text(report.get("message")) or "Rapor oluşturulamadı.", "yellow"))
        return lines

    def render(self, ui, page, data):
        self._collect()
        rows, cols = ui.win.getmaxyx()
        ui.win.erase()
        if rows < 11 or cols < 41:
            ui.text(1, 1, TITLES.get(page, "Panel"), ui.cyan | ui.bold)
            ui.text(3, 1, "Daha geniş bir terminal kullanın.", ui.white)
            ui.win.refresh()
            return
        width = min(192, cols - (10 if cols >= 156 else 4))
        if cols >= 156:
            width -= (width - 12) % 4
        left = (cols - width) // 2
        content_width = width - 4
        frame_height = min(61, rows - 2) if cols >= 156 and rows >= 48 else rows - 2
        title_y = (rows - frame_height) // 2
        footer_y = title_y + frame_height - 1
        ui.text(title_y, left, "Ortaksistem Os Panel / " + TITLES.get(page, "Panel"), ui.cyan | ui.bold, width)
        menu_end = ui.navigation(title_y + 2, left)
        if page == 4:
            lines = self._health_lines(data)
        elif page == 5:
            lines = self._history_lines(content_width)
        elif page == 6:
            lines = self._servers_lines(content_width)
        elif page == 7:
            lines = self._updates_lines(content_width)
        elif page == 8:
            lines = self._services_lines()
        else:
            lines = self._report_lines(data)

        top = max(title_y + 5, menu_end + 2)
        panel_height = footer_y - top
        if panel_height < 4:
            ui.win.refresh()
            return
        ui.box(top, left, panel_height, width, TITLES.get(page, "Panel"))
        display_lines = []
        for line, color in lines:
            if color is None:
                display_lines.append((line, color))
                continue
            indent = line[:min(2, len(line) - len(line.lstrip()))]
            display_lines.extend((part, color) for part in wrap(line, content_width, subsequent_indent=indent) or [""])

        visible = panel_height - 3
        ui.scroll = min(max(0, ui.scroll), max(0, len(display_lines) - visible))
        for position, (line, color) in enumerate(display_lines[ui.scroll:ui.scroll + visible], top + 1):
            if color is not None:
                ui.text(position, left + 2, line, getattr(ui, color), content_width)
                continue
            column = left + 2
            right = column + content_width
            for text, color in line:
                if column >= right:
                    break
                style = getattr(ui, color) | (ui.bold if color in ("blue", "green") else 0)
                ui.text(position, column, text, style, right - column)
                column += len(text)
        if len(display_lines) > visible:
            start, end = ui.scroll + 1, min(ui.scroll + visible, len(display_lines))
            ui.text(footer_y - 2, left + 2, f"↑/↓ Kaydır  {start}–{end}/{len(display_lines)}", ui.cyan, content_width)
        exit_label = "Q Çıkış"
        ui.text(footer_y, left, self.notice(), ui.yellow, width - len(exit_label) - 2)
        ui.right(footer_y, left + width - 1, exit_label, ui.cyan)
        ui.win.refresh()
