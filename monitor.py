#!/usr/bin/env python3
try:
    import curses
except ImportError:
    curses = None
import csv
import glob
import json
import locale
import os
import shutil
import socket
import platform
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

from monitor_cycle import PageCycle
from monitor_health import sensor_metrics

NET = Path("/sys/class/net")
GIB = 1024 ** 3
TICKS = os.sysconf("SC_CLK_TCK") if sys.platform.startswith("linux") else None
PAGE = os.sysconf("SC_PAGE_SIZE") if sys.platform.startswith("linux") else None
HISTORY = 96


def read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def number(value):
    try:
        parsed = float(value)
        return parsed if float("-inf") < parsed < float("inf") else None
    except (ValueError, TypeError):
        return None


def command(args, timeout=1.8):
    try:
        result = subprocess.run(args, text=True, capture_output=True, timeout=timeout, errors="replace")
        return result.stdout.strip() if not result.returncode else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def format_value(value, suffix="", precision=1):
    return "--" if value is None else f"{value:.{precision}f}{suffix}"


def delta(new, old, elapsed, scale=1):
    if new is None or old is None or elapsed <= 0 or new < old:
        return None
    return (new - old) * scale / elapsed


def cpu_counters():
    result = {}
    for line in read("/proc/stat").splitlines():
        fields = line.split()
        if not fields or not (fields[0] == "cpu" or fields[0][3:].isdigit() and fields[0].startswith("cpu")):
            continue
        values = [int(item) for item in fields[1:9]]
        result[fields[0]] = sum(values), values[3] + values[4]
    return result


def cpu_fraction(current, previous):
    if not previous or current[0] <= previous[0]:
        return None
    return max(0, min(1, 1 - (current[1] - previous[1]) / (current[0] - previous[0])))


def memory():
    return {
        key.rstrip(":"): int(value) * 1024
        for key, value, *_ in (line.split() for line in read("/proc/meminfo").splitlines())
        if value.isdecimal()
    }


def disk_counters():
    counters = {}
    for disk in Path("/sys/block").glob("*"):
        if not (disk / "device").exists():
            continue
        fields = read(disk / "stat").split()
        if len(fields) >= 7:
            counters[disk.name] = number(fields[2]), number(fields[6])
    return counters


def disk_rates(current, previous, elapsed):
    for index in range(2):
        rates = [delta(values[index], previous[name][index], elapsed, 512e-6)
                 for name, values in current.items() if name in previous]
        known = [rate for rate in rates if rate is not None]
        yield sum(known) if known else None


def network_interface():
    available = {item.name: item for item in NET.glob("*") if item.name != "lo"}
    requested = os.environ.get("ORTAKSISTEM_NET_INTERFACE")
    if requested in available:
        return available[requested]
    routes = []
    for line in read("/proc/net/route").splitlines()[1:]:
        fields = line.split()
        if len(fields) > 6 and fields[0] in available and fields[1] == "00000000":
            try:
                if int(fields[3], 16) & 1:
                    routes.append((int(fields[6]), fields[0]))
            except ValueError:
                continue
    if routes:
        return available[min(routes)[1]]
    for line in read("/proc/net/ipv6_route").splitlines():
        fields = line.split()
        if len(fields) >= 10 and fields[0] == "0" * 32 and fields[1] == "00" and fields[-1] in available:
            return available[fields[-1]]
    return min(available.values(), key=lambda item: (read(item / "operstate") != "up", item.name), default=None)


def cpu_identity():
    for line in read("/proc/cpuinfo").splitlines():
        key, _, value = line.partition(":")
        if key.strip() in {"model name", "Hardware", "Processor"} and value.strip():
            return value.strip()
    return platform.machine()


def release_name():
    for line in read("/etc/os-release").splitlines():
        key, _, value = line.partition("=")
        if key == "PRETTY_NAME":
            return value.strip().strip('"').strip("'")
    return platform.system()


def system_times():
    age = read("/proc/uptime").split()
    uptime = number(age[0]) if age else None
    values = [number(value) for value in read("/proc/loadavg").split()[:3]]
    return uptime, values if len(values) == 3 and all(value is not None for value in values) else []


def uptime_label(seconds):
    if seconds is None:
        return "--"
    days, seconds = divmod(int(seconds), 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes = seconds // 60
    if days:
        return f"{days} gün {hours} sa {minutes} dk"
    return f"{hours} sa {minutes} dk"


def load_label(load):
    return " / ".join(f"{value:.2f}" for value in load) if load else "--"


def process_counters():
    counters = {}
    for pid_path in glob.iglob("/proc/[0-9]*"):
        proc = Path(pid_path)
        if not proc.name.isdecimal():
            continue
        name = "".join(char for char in read(proc / "comm") if char.isprintable()).strip()
        fields = read(proc / "stat").rpartition(") ")[2].split()
        if not name or len(fields) <= 21:
            continue
        try:
            ticks = int(fields[11]) + int(fields[12])
            started = int(fields[19])
            rss = max(0, int(fields[21])) * PAGE
        except ValueError:
            continue
        counters[int(proc.name)] = name, ticks, started, rss
    return counters


def rank_processes(current, previous, elapsed):
    if not TICKS:
        return [], []
    cpu, ram = [], []
    for pid, (name, ticks, started, rss) in current.items():
        old = previous.get(pid)
        pct = delta(ticks, old[1], elapsed, 100 / TICKS) if old and old[2] == started else None
        if pct is not None:
            cpu.append((name, pid, pct))
        ram.append((name, pid, rss))
    return [sorted(items, key=lambda item: (-item[2], item[1]))[:3] for items in (cpu, ram)]


class Telemetry:
    def __init__(self):
        self.os_name = release_name()
        self.cpu_name = cpu_identity()
        self.nvidia = shutil.which("nvidia-smi")
        self.previous = {}
        self.hist = {key: deque(maxlen=HISTORY) for key in ("cpu", "gpu", "rx", "tx")}
        self.host = socket.gethostname()

    def sample(self):
        now = time.monotonic()
        old = self.previous
        elapsed = now - old.get("time", now)
        counters = cpu_counters()
        loads = {key: cpu_fraction(value, old.get("cpu", {}).get(key)) for key, value in counters.items()}
        interface = network_interface()
        interface_name = interface.name if interface else None
        if interface_name != old.get("interface"):
            self.hist["rx"].clear()
            self.hist["tx"].clear()
        rx = number(read(interface / "statistics/rx_bytes")) if interface else None
        tx = number(read(interface / "statistics/tx_bytes")) if interface else None
        same_interface = interface_name == old.get("interface")
        received = delta(rx, old.get("rx"), elapsed, 8e-6) if same_interface else None
        sent = delta(tx, old.get("tx"), elapsed, 8e-6) if same_interface else None
        speed = number(read(interface / "speed")) if interface else None
        if speed is not None and speed <= 0:
            speed = None
        disks = disk_counters()
        disk_read, disk_write = disk_rates(disks, old.get("disks", {}), elapsed)
        mem = memory()
        ram = mem.get("MemTotal", 0)
        ram_used = max(0, ram - mem.get("MemAvailable", ram))
        cache = max(0, mem.get("Cached", 0) + mem.get("SReclaimable", 0) - mem.get("Shmem", 0))
        swap = mem.get("SwapTotal", 0)
        swap_used = max(0, swap - mem.get("SwapFree", swap))
        storage_path = Path("/")
        try:
            storage = shutil.disk_usage(storage_path)
        except OSError:
            storage = None
        gpu_query = "name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,fan.speed"
        gpu_output = command([self.nvidia, f"--query-gpu={gpu_query}", "--format=csv,noheader,nounits"]) if self.nvidia else ""
        gpu_row = next(csv.reader(gpu_output.splitlines()), [])
        gpu_name = gpu_row[0].strip() if gpu_row else ""
        gpu = ([number(value.strip()) for value in gpu_row[1:]] + [None] * 5)[:5]
        gpu_fan = number(gpu_row[6].strip()) if len(gpu_row) > 6 else None
        sensors = sensor_metrics()
        uptime, load = system_times()
        process_time = time.monotonic()
        processes = process_counters() if PAGE else {}
        process_elapsed = process_time - old.get("process_time", process_time)
        top_cpu, top_ram = rank_processes(processes, old.get("processes", {}), process_elapsed)

        for key, value in (("cpu", loads.get("cpu")), ("gpu", gpu[0] / 100 if gpu[0] is not None else None),
                           ("rx", received), ("tx", sent)):
            self.hist[key].append(value)
        recent = [value for key in ("rx", "tx") for value in self.hist[key] if value is not None]
        network_scale = max(1.0, speed or 0, max(recent, default=0))
        self.previous = dict(time=now, cpu=counters, interface=interface_name, rx=rx, tx=tx, disks=disks, processes=processes, process_time=process_time)
        package_tools = {"apt", "apt-get", "aptitude", "dpkg", "unattended-upgr", "dnf", "dnf5",
                         "rpm", "yum", "pacman", "zypper", "apk", "packagekitd"}
        transfer_tools = {"curl", "wget", "wget2", "aria2c", "rsync", "scp", "sftp",
                          "rclone", "git-remote-http", "transmission-da", "axel"}
        names = {entry[0].lower() for entry in processes.values()}
        package_activity = sorted(names & package_tools)
        transfer_activity = sorted(names & transfer_tools)
        return locals()


class Dashboard:
    def __init__(self, window):
        self.win = window
        self.telemetry = Telemetry()
        choices = {str(page) for page in range(1, 10)}
        initial = int(sys.argv[1]) if len(sys.argv) == 2 and sys.argv[1] in choices else 1
        self.features = None
        self.cycle = PageCycle(initial)
        if len(sys.argv) == 2 and sys.argv[1] in choices:
            self.cycle.manual(initial)
        self.scroll = 0
        palette = (curses.COLOR_CYAN, curses.COLOR_GREEN, curses.COLOR_BLUE,
                   curses.COLOR_MAGENTA, curses.COLOR_YELLOW, curses.COLOR_WHITE)
        if curses.has_colors() and curses.COLOR_PAIRS > 7:
            background = curses.COLOR_BLACK
            try:
                curses.use_default_colors()
                background = -1
            except curses.error:
                pass
            for pair, color in enumerate(palette, 1):
                curses.init_pair(pair, color, background)
            curses.init_pair(7, curses.COLOR_BLACK, curses.COLOR_WHITE)
            if curses.COLOR_PAIRS > 8:
                curses.init_pair(8, curses.COLOR_WHITE, curses.COLOR_RED)
            styles = [curses.color_pair(index) for index in range(1, 7)]
        else:
            styles = [curses.A_NORMAL] * len(palette)
        self.cyan, self.green, self.blue, self.pink, self.yellow, self.white = styles
        self.bold = curses.A_BOLD
        self.win.keypad(True)
        try:
            curses.curs_set(0)
        except curses.error:
            pass

    def text(self, y, x, text, style=0, limit=None):
        rows, cols = self.win.getmaxyx()
        if y < 0 or y >= rows or x < 0 or x >= cols - 1:
            return
        cap = cols - x - 1 if limit is None else min(cols - x - 1, limit)
        if cap > 0:
            try:
                self.win.addnstr(y, x, str(text), cap, style)
            except curses.error:
                pass

    def navigation(self, y, x):
        selected = 0 if self.cycle.automatic else self.cycle.page
        labels = ("1 Canlı İzleme", "2 Donanım", "3 Aygıtlar", "4 Sağlık", "5 Geçmiş",
                  "6 Sunucular", "7 Güncellemeler", "8 Servis ve Yedek", "9 Rapor", "0 Otomatik")
        _, cols = self.win.getmaxyx()
        first = x
        limit = min(cols - 2, first + 190)
        for number, label in enumerate(labels, 1):
            label = f" {label} "
            if x != first and x + len(label) >= limit:
                y += 1
                x = first
            active = number % 10 == selected
            style = self.white | self.bold
            if active:
                style = curses.color_pair(7) if curses.has_colors() and curses.COLOR_PAIRS > 7 else curses.A_REVERSE
            self.text(y, x, label, style)
            x += len(label) + 1
        return y

    def right(self, y, right, text, style=0):
        self.text(y, right - len(text) + 1, text, style)

    def box(self, y, x, height, width, label):
        edge = self.blue | self.bold
        self.win.hline(y, x + 1, curses.ACS_HLINE, width - 2, edge)
        self.win.hline(y + height - 1, x + 1, curses.ACS_HLINE, width - 2, edge)
        self.win.vline(y + 1, x, curses.ACS_VLINE, height - 2, edge)
        self.win.vline(y + 1, x + width - 1, curses.ACS_VLINE, height - 2, edge)
        for dy, dx, glyph in ((0, 0, curses.ACS_ULCORNER), (0, width - 1, curses.ACS_URCORNER),
                              (height - 1, 0, curses.ACS_LLCORNER),
                              (height - 1, width - 1, curses.ACS_LRCORNER)):
            self.win.addch(y + dy, x + dx, glyph, edge)
        self.text(y, x + 3, f" {label} ", self.cyan | self.bold, width - 6)

    def bar(self, y, x, width, fraction, style):
        width = max(0, width)
        filled = min(width, max(0, round(width * fraction))) if fraction is not None else 0
        if width:
            self.win.hline(y, x, curses.ACS_HLINE, width, self.blue)
        if filled:
            self.win.hline(y, x, curses.ACS_BLOCK, filled, style | self.bold)

    def trend(self, name, span, scale=100):
        values = [item * scale for item in list(self.telemetry.hist[name])[-span:] if item is not None]
        if not values:
            return "--", "--"
        return f"{sum(values)/len(values):.1f}", f"{max(values):.1f}"

    def graph(self, y, x, height, width, name, style, scale=1):
        history = list(self.telemetry.hist[name])[-width:]
        self.win.hline(y + height // 2, x, curses.ACS_HLINE, width, self.blue | curses.A_DIM)
        for i, value in enumerate(history, start=width - len(history)):
            if value is None:
                continue
            value /= scale
            size = min(height, max(1, round(value * height)))
            glyph = curses.ACS_HLINE if value < 0.01 else curses.ACS_BLOCK
            self.win.vline(y + height - size, x + i, glyph, size, style | self.bold)
        self.win.hline(y + height, x, curses.ACS_HLINE, width, self.blue)

    def heat_style(self, temperature):
        if temperature is None:
            return self.white | curses.A_DIM
        if temperature >= 90:
            return curses.color_pair(8) | self.bold if curses.has_colors() and curses.COLOR_PAIRS > 8 else self.pink | self.bold
        if temperature >= 75:
            return self.yellow | self.bold
        return self.green | self.bold

    def draw_fan(self, y, x, speed, color):
        blades = (("\\\\ | /", "  o  ", "/ | \\\\"), ("  |  ", "- o -", "  |  "),
                  ("/ | \\\\", "  o  ", "\\\\ | /"), (" -|- ", "  o  ", " -|- "))
        phase = int(time.monotonic() // 2) % len(blades) if speed and speed > 0 else 0
        for row, glyph in enumerate(blades[phase], y):
            self.text(row, x, glyph, color | self.bold)
        label = "Ölçüm yok" if speed is None else f"{speed:.0f}%"
        self.text(y + 3, x - 2, label, color)

    def quick(self, y, x, width, label, value, detail, fraction, color, icon):
        self.box(y, x, 7, width, label)
        self.text(y + 2, x + 3, value, color | self.bold, width - 13)
        self.text(y + 3, x + 3, detail, self.white, width - 13)
        for row, glyph in enumerate(icon, y + 1):
            self.text(row, x + width - 8, glyph, color | self.bold, 6)
        self.bar(y + 5, x + 3, width - 6, fraction, color)

    def display(self, data):
        self.win.erase()
        rows, cols = self.win.getmaxyx()
        if rows < 48 or cols < 156:
            title = "Ortaksistem Os Panel | Canlı İzleme"
            self.text(1, 2, title, self.cyan | self.bold)
            content_y = self.navigation(3, 2) + 2
            cpu = data["loads"].get("cpu")
            cpu_temp = data["sensors"].get("cpu_temperature")
            storage = data["storage"]
            disk_free = format_value(storage.free / GIB if storage else None, " GiB")
            items = (
                (f"CPU {format_value(cpu * 100 if cpu is not None else None, '%')}", self.cyan),
                (f"RAM {data['ram_used']/GIB:.1f} / {data['ram']/GIB:.1f} GiB", self.green),
                (f"GPU {format_value(data['gpu'][0], '%')} | VRAM {format_value(data['gpu'][1], ' MiB')}", self.pink),
                (f"DİSK {disk_free} boş | Oku {format_value(data['disk_read'], ' MB/s')} / Yaz {format_value(data['disk_write'], ' MB/s')}", self.green),
                (f"Ağ ({data['interface_name'] or '--'}) RX {format_value(data['received'], ' Mbit/s')} | TX {format_value(data['sent'], ' Mbit/s')}", self.cyan),
                (f"CPU {format_value(cpu_temp, ' °C')}  |  GPU {format_value(data['gpu'][3], ' °C')}  |  Fan {format_value(data['gpu_fan'], '%', 0)}", self.heat_style(cpu_temp)),
                (self.transfer_text(data), self.green),
                (self.activity_text(data), self.white),
                (f"Süre {uptime_label(data['uptime'])} | Yük 1/5/15 dk {load_label(data['load'])}", self.white),
            )
            visible = items[:max(0, rows - 3 - content_y)]
            for index, (line, color) in enumerate(visible, content_y):
                self.text(index, 2, line, color | self.bold)
            process_y = content_y + len(visible) + 1
            process_count = min(3, rows - 4 - process_y)
            if process_count > 0:
                self.draw_processes(data, process_y, 2, cols - 4, process_count)
            notice = self.features.notice() if self.features else ""
            self.text(rows-3, 2, notice, self.yellow | self.bold)
            self.text(rows-2, 2, "0 Otomatik   |   Tab Geçiş   |   Q Çıkış", self.cyan)
            self.win.refresh()
            return

        width = min(192, cols - 10)
        width -= (width - 12) % 4
        left = (cols - width) // 2
        medium = rows < 64
        top = (rows - (47 if medium else 61)) // 2
        right = left + width - 1
        gutter = 4
        column = (width - gutter) // 2
        mid = left + column + gutter
        small = (width - 5 * gutter) // 6
        tile_left = left + (width - 6 * small - 5 * gutter) // 2
        cpu = data["loads"].get("cpu")
        gpu, vram, vram_total, temp, power = data["gpu"]
        ram, used, cache = data["ram"], data["ram_used"], data["cache"]
        speed = data["speed"]
        storage = data["storage"]

        self.text(top, left, "Ortaksistem Os Panel  /  Canlı İzleme", self.cyan | self.bold)
        self.right(top, right, time.strftime("%d.%m.%Y  %H:%M:%S"), self.white | self.bold)
        self.navigation(top + 2, left)
        notice = self.features.notice() if self.features else ""
        if notice:
            self.right(top, right - 24, notice[:56], self.yellow | self.bold)
        self.win.hline(top + 3, left, curses.ACS_HLINE, width, self.blue | self.bold)

        disk_use = storage.used / storage.total if storage and storage.total else None
        tiles = (
            ("CPU", format_value(cpu * 100 if cpu is not None else None, "%"),
             f"{len(data['loads']) - int('cpu' in data['loads'])} işlemci", cpu, self.cyan,
             ("+===+", "|[:] |", "+===+")),
            ("RAM", f"{used / GIB:.1f} GiB", f"/ {ram / GIB:.0f} GiB", used / ram if ram else None, self.green,
             ("+---+", "|::: |", "+-++-")),
            ("GPU", format_value(gpu, "%", 0), format_value(temp, " °C"),
             gpu / 100 if gpu is not None else None, self.pink, ("+---+", "|o o|", "+---+")),
            ("VRAM", format_value(vram, " MiB", 0), format_value(vram_total, " MiB", 0),
             vram / vram_total if vram is not None and vram_total else None, self.cyan, ("+---+", "|===|", "+---+")),
            ("DİSK", format_value(disk_use*100 if disk_use is not None else None, "%"),
             format_value(storage.free/GIB if storage else None, " GiB boş", 0), disk_use, self.green, ("+---+", "| o |", "+===+")),
            ("AĞ", format_value(speed, " Mbit/s", 0), data["interface_name"] or "Arayüz yok",
             data["received"] / data["network_scale"] if data["received"] is not None else None,
             self.cyan, ("  ^  ", "^ | v", "  v  ")),
        )
        for index, tile in enumerate(tiles):
            self.quick(top + 5, tile_left + index * (small + gutter), small, *tile)

        upper = top + (13 if medium else 14)
        panel_height = 11 if medium else 16
        self.box(upper, left, panel_height, column, "İŞLEMCİ   /   CPU")
        self.box(upper, mid, panel_height, column, "GRAFİK İŞLEMCİSİ / " + (data["gpu_name"] or "VERİ YOK"))
        self.text(upper + 2, left + 3, "Toplam yük  |  Son 3 dk", self.white)
        cpu_avg, cpu_peak = self.trend("cpu", column - 6)
        cpu_now = format_value(cpu * 100 if cpu is not None else None, "%")
        self.right(upper + 2, left + column - 4, f"Ort. {cpu_avg}%  |  Tepe {cpu_peak}%  |  Şimdi {cpu_now}", self.cyan | self.bold)
        graph_height = 3 if medium else 4
        self.graph(upper + 3, left + 3, graph_height, column - 6, "cpu", self.cyan)
        step = (column - 7) // 4
        threads = sorted((key for key in data["loads"] if key != "cpu"), key=lambda key: int(key[3:]))
        thread_count = 4 if medium else 16
        for index, thread in enumerate(threads[:thread_count]):
            load = data["loads"][thread]
            line, group = divmod(index, 4)
            cx, cy = left + 3 + group * step, upper + (7 if medium else 9) + line
            self.text(cy, cx, f"{int(thread[3:]):02}", self.white)
            self.bar(cy, cx + 3, max(4, step - 9), load, self.cyan)
            self.right(cy, cx + step - 2, format_value(load * 100 if load is not None else None, "%", 0), self.white)

        cpu_detail = upper + (8 if medium else 13)
        self.text(cpu_detail, left + 3, f"{self.telemetry.cpu_name}  |  İlk {min(thread_count, len(threads))}/{len(threads)} işlemci", self.white, column - 6)
        cpu_temp = data["sensors"].get("cpu_temperature")
        fan = next((item for item in data["sensors"].get("fans", [])
                    if "cpu" in item.get("label", "").casefold()), None)
        fan_text = f"{fan['label']} {fan['rpm']:.0f} RPM" if fan else "CPU fanı ölçümü yok"
        self.text(cpu_detail + 1, left + 3, f"CPU {format_value(cpu_temp, ' °C')}   |   {fan_text}", self.heat_style(cpu_temp), column-29)
        self.bar(cpu_detail + 1, left + column - 24, 20, cpu_temp / 100 if cpu_temp is not None else None, self.heat_style(cpu_temp))
        self.text(upper + 2, mid + 3, "GPU yükü  |  Son 3 dk", self.white)
        gpu_avg, gpu_peak = self.trend("gpu", column - 6)
        gpu_now = format_value(gpu, "%", 0)
        self.right(upper + 2, right - 3, f"Ort. {gpu_avg}%  |  Tepe {gpu_peak}%  |  Şimdi {gpu_now}", self.pink | self.bold)
        self.graph(upper + 3, mid + 3, graph_height, column - (24 if medium else 6), "gpu", self.pink)
        vram_row = upper + (7 if medium else 9)
        self.text(vram_row, mid + 3, "VRAM", self.white)
        self.right(vram_row, right - 3, f"{format_value(vram, ' MiB', 0)} / {format_value(vram_total, ' MiB', 0)}", self.pink | self.bold)
        self.bar(vram_row + 1, mid + 3, column - 6, vram / vram_total if vram is not None and vram_total else None, self.pink)
        self.text(upper + (9 if medium else 12), mid + 3, f"Sıcaklık {format_value(temp, ' °C')}   |   Güç {format_value(power, ' W')}",
                  self.heat_style(temp), column - 25)
        if not medium:
            self.bar(upper + 13, mid + 3, max(12, column-25), temp / 100 if temp is not None else None, self.heat_style(temp))
        self.draw_fan(upper + (3 if medium else 11), right - 12, data["gpu_fan"], self.pink if data["gpu_fan"] is not None else self.white | curses.A_DIM)

        lower = top + (25 if medium else 31)
        self.box(lower, left, panel_height, column, "BELLEK   /   DEPOLAMA")
        self.box(lower, mid, panel_height, column, "AĞ   /   " + (data["interface_name"] or "ARAYÜZ YOK"))
        self.text(lower + 2, left + 3, "Kullanılan RAM", self.white)
        self.right(lower + 2, left + column - 4, f"{used/GIB:.2f} / {ram/GIB:.2f} GiB", self.green | self.bold)
        self.bar(lower + 3, left + 3, column - 6, used / ram if ram else None, self.green)
        self.text(lower + (4 if medium else 5), left + 3, f"Önbellek {cache/GIB:.2f} GiB  |  Swap {data['swap_used']/GIB:.2f} / {data['swap']/GIB:.2f} GiB", self.white)
        disk_row = lower + (6 if medium else 8)
        self.text(disk_row, left + 3, f"Dosya sistemi  {data['storage_path']}", self.white, column-30)
        if storage and storage.total:
            self.right(disk_row, left + column - 4, f"{storage.free/GIB:.1f} GiB boş", self.green | self.bold)
        self.bar(disk_row + 1, left + 3, column - 6, 1-storage.free/storage.total if storage and storage.total else None, self.green)
        self.text(disk_row + 3, left + 3,
                  f"Okuma {format_value(data['disk_read'], ' MB/s')}  |  Yazma {format_value(data['disk_write'], ' MB/s')}", self.white)

        for offset, title, key, color, value in ((2, "ALMA  /  RX", "rx", self.green, data["received"]),
                                                  (6 if medium else 8, "GÖNDERME  /  TX", "tx", self.cyan, data["sent"])):
            self.text(lower + offset, mid + 3, f"{title}  |  Ölçek {format_value(data['network_scale'], ' Mbit/s', 0)}", self.white)
            self.right(lower + offset, right - 3, format_value(value, " Mbit/s"), color | self.bold)
            self.graph(lower + offset + 1, mid + 3, 2 if medium else 3,
                       column - 6, key, color, scale=data["network_scale"])

        if data["interface_name"] and not medium:
            _, rx_peak = self.trend("rx", column - 6, 1)
            _, tx_peak = self.trend("tx", column - 6, 1)
            self.text(lower + 14, mid + 3, f"Yakın dönem tepe   RX {rx_peak} / TX {tx_peak} Mbit/s", self.white)

        hero = top + (37 if medium else 48)
        self.box(hero, left, 8 if medium else 11, width, "AKTARIMLAR VE İŞLEMLER")
        self.text(hero + 2, left + 3, self.transfer_text(data), self.green | self.bold, column - 6)
        meter_width = max(6, (column - 12) // 2)
        scale = data["network_scale"]
        self.bar(hero + 3, left + 3, meter_width, data["received"] / scale if data["received"] is not None else None, self.green)
        self.bar(hero + 3, left + 6 + meter_width, meter_width,
                 data["sent"] / scale if data["sent"] is not None else None, self.cyan)
        self.text(hero + 4, left + 3, self.activity_text(data), self.white, column - 6)
        rx_total = format_value(data["rx"] / GIB if data["rx"] is not None else None, " GiB", 2)
        tx_total = format_value(data["tx"] / GIB if data["tx"] is not None else None, " GiB", 2)
        self.text(hero + (5 if medium else 6), left + 3, f"Arayüz sayaçları  İndirilen {rx_total}  |  Yüklenen {tx_total}", self.white, column - 6)
        self.text(hero + (6 if medium else 8), left + 3, f"Süre {uptime_label(data['uptime'])}  |  Yük 1/5/15 dk {load_label(data['load'])}", self.white, column - 6)
        self.draw_processes(data, hero + 3, mid + 2, column - 6)
        footer = top + (46 if medium else 60)
        self.text(footer, left, "Tab  Sonraki sayfa   |   Q  Çıkış", self.cyan)
        self.right(footer, right, "2 sn yenileme", self.white)
        self.win.refresh()

    @staticmethod
    def transfer_text(data):
        down = data["received"]
        up = data["sent"]
        return (f"İNDİRME  {format_value(down / 8 if down is not None else None, ' MB/sn')}   |   "
                f"YÜKLEME  {format_value(up / 8 if up is not None else None, ' MB/sn')}")

    @staticmethod
    def activity_text(data):
        if data["package_activity"]:
            return "Paket işlemi görülüyor  |  " + ", ".join(data["package_activity"])
        if data["transfer_activity"]:
            return "Görülen aktarım araçları  |  " + ", ".join(data["transfer_activity"])
        return "Aktarım aracı veya paket işlemi görülmedi."

    def draw_processes(self, data, y, x, width, count=3):
        if width < 48:
            return
        column = width // 2
        for position, label, items, suffix in (
            (x, "En çok CPU kullananlar", data["top_cpu"], "%"),
            (x + column, "En çok RAM kullananlar (RSS)", data["top_ram"], " MiB"),
        ):
            self.text(y, position, label, self.cyan | self.bold, column-2)
            if not items:
                status = "Ölçüm bekleniyor" if data["processes"] else "Okunabilir süreç verisi yok"
                self.text(y+1, position, status, self.yellow, column-2)
                continue
            for row, (name, pid, metric) in enumerate(items[:count], y+1):
                value = format_value(metric if suffix == "%" else metric / 1024**2, suffix)
                self.text(row, position, f"{pid:>7}  {name}", self.white, max(1, column-12))
                self.right(row, position+column-3, value, self.green | self.bold)

    def run(self):
        from monitor_features import Features
        from monitor_hardware import inventory_page

        self.features = Features()
        previous_page = None
        try:
            while True:
                started = time.monotonic()
                sample = self.telemetry.sample()
                page = self.cycle.advance()
                self.features.tick(sample, page)
                if page != previous_page:
                    self.scroll = 0
                previous_page = page
                if page == 1:
                    self.display(sample)
                elif page in (2, 3):
                    inventory_page(self, page)
                else:
                    self.features.render(self, page, sample)
                remaining = max(0, 2 - (time.monotonic() - started))
                self.win.timeout(self.cycle.wait_ms(int(remaining * 1000)))
                key = self.win.getch()
                if key in (ord("q"), ord("Q")):
                    return
                if ord("1") <= key <= ord("9"):
                    self.scroll = 0
                    self.cycle.manual(int(chr(key)))
                elif key == ord("0"):
                    self.scroll = 0
                    self.cycle.start_automatic()
                elif key == 9:
                    self.scroll = 0
                    self.cycle.manual(self.cycle.next_page(page))
                elif page == 9 and key in (ord("e"), ord("E"), ord("c"), ord("C")):
                    self.features.export(sample, kind="csv" if key in (ord("c"), ord("C")) else "json")
                elif page != 1:
                    jump = max(1, self.win.getmaxyx()[0] - 8)
                    amounts = {curses.KEY_UP: -1, curses.KEY_DOWN: 1, curses.KEY_PPAGE: -jump, curses.KEY_NPAGE: jump}
                    if key in amounts:
                        self.cycle.manual(page)
                        self.scroll = max(0, self.scroll + amounts[key])
        finally:
            self.features.close()


def snapshot():
    telemetry = Telemetry()
    telemetry.sample()
    time.sleep(0.25)
    data = telemetry.sample()
    cpu = data["loads"].get("cpu")
    gpu, used, total, _, _ = data["gpu"]
    disk = data["storage"]
    return {
        "name": telemetry.host,
        "cpu": round(cpu * 100, 1) if cpu is not None else None,
        "ram": {"used_gib": round(data["ram_used"] / GIB, 2), "total_gib": round(data["ram"] / GIB, 2)},
        "disk": {"used_gib": round(disk.used/GIB, 2), "total_gib": round(disk.total/GIB, 2),
                 "free_gib": round(disk.free/GIB, 2)} if disk else None,
        "gpu": {"name": data["gpu_name"], "utilization_pct": gpu, "used_mib": used, "total_mib": total},
        "network": {"interface": data["interface_name"], "rx_mbps": data["received"], "tx_mbps": data["sent"]},
    }


def main():
    if not sys.platform.startswith("linux"):
        print("Bu izleme paneli Linux üzerinde çalışır.", file=sys.stderr)
        return 1
    if curses is None:
        print("İzleme paneli için Python curses modülü gerekiyor.", file=sys.stderr)
        return 1
    if sys.argv[1:] == ["--snapshot"]:
        print(json.dumps(snapshot(), ensure_ascii=False, allow_nan=False))
        return 0
    if not sys.stdin.isatty() or not sys.stdout.isatty() or not os.environ.get("TERM"):
        print("İzleme panelini bir Linux konsolunda veya etkileşimli SSH terminalinde açın.", file=sys.stderr)
        return 1
    if locale.nl_langinfo(locale.CODESET).lower().replace("-", "") == "utf8":
        # Some UTF-8 terminal clients advertise VT100 drawing but display its ASCII codes.
        os.environ.setdefault("NCURSES_NO_UTF8_ACS", "1")
    try:
        curses.wrapper(lambda screen: Dashboard(screen).run())
    except curses.error as error:
        print(f"Terminal başlatılamadı: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
