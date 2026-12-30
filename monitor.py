#!/usr/bin/env python3
try:
    import curses
except ImportError:
    curses = None
import csv
import glob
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
        gpu_query = "name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw"
        gpu_output = command([self.nvidia, f"--query-gpu={gpu_query}", "--format=csv,noheader,nounits"]) if self.nvidia else ""
        gpu_row = next(csv.reader(gpu_output.splitlines()), [])
        gpu_name = gpu_row[0].strip() if gpu_row else ""
        gpu = ([number(value.strip()) for value in gpu_row[1:]] + [None] * 5)[:5]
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
        return locals()


class Dashboard:
    def __init__(self, window):
        self.win = window
        self.telemetry = Telemetry()
        initial = int(sys.argv[1]) if len(sys.argv) == 2 and sys.argv[1] in {"1", "2", "3"} else 1
        self.cycle = PageCycle(initial)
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
        selected = 4 if self.cycle.automatic else self.cycle.page
        for index, label in enumerate(("1 Canlı İzleme", "2 Donanım", "3 Aygıtlar", "4 Otomatik"), 1):
            style = self.cyan | self.bold | curses.A_REVERSE if index == selected else self.white | self.bold
            label = f" {label} "
            self.text(y, x, label, style)
            x += len(label) + 2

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

    def quick(self, y, x, width, label, value, detail, fraction, color):
        self.box(y, x, 7, width, label)
        self.text(y + 2, x + 3, value, color | self.bold, width - 6)
        self.text(y + 3, x + 3, detail, self.white, width - 6)
        self.bar(y + 5, x + 3, width - 6, fraction, color)

    def display(self, data):
        self.win.erase()
        rows, cols = self.win.getmaxyx()
        if rows < 64 or cols < 132:
            title = "Ortaksistem Os Panel | Canlı İzleme"
            self.text(1, 2, title, self.cyan | self.bold)
            self.navigation(3, 2)
            items = (
                f"CPU {format_value(data['loads'].get('cpu', 0) * 100, '%') if data['loads'].get('cpu') is not None else '--'}",
                f"RAM {data['ram_used']/GIB:.1f} / {data['ram']/GIB:.1f} GiB",
                f"GPU {format_value(data['gpu'][0], '%')} | VRAM {format_value(data['gpu'][1], ' MiB')}",
                f"Ağ ({data['interface_name'] or '--'}) RX {format_value(data['received'], ' Mbit/s')} | TX {format_value(data['sent'], ' Mbit/s')}",
                f"Uptime {uptime_label(data['uptime'])} | Yük 1/5/15 dk {load_label(data['load'])}",
            )
            for index, line in enumerate(items, 5):
                self.text(index, 2, line, self.white | self.bold)
            if rows >= 17:
                self.draw_processes(data, 10, 2, cols-4, min(3, rows-14))
            self.text(min(rows-2, 18), 2, "Tab: Sonraki sayfa  |  Q: Çıkış", self.cyan)
            self.win.refresh()
            return

        width = min(192, cols - 10)
        width -= (width - 12) % 4
        left = (cols - width) // 2
        top = (rows - 61) // 2
        right = left + width - 1
        gutter = 4
        column = (width - gutter) // 2
        mid = left + column + gutter
        small = (width - 3 * gutter) // 4
        cpu = data["loads"].get("cpu")
        gpu, vram, vram_total, temp, power = data["gpu"]
        ram, used, cache = data["ram"], data["ram_used"], data["cache"]
        speed = data["speed"]
        storage = data["storage"]

        self.text(top, left, "Ortaksistem Os Panel  /  Canlı İzleme", self.cyan | self.bold)
        self.right(top, right, time.strftime("%d.%m.%Y  %H:%M:%S"), self.white | self.bold)
        self.navigation(top + 2, left)
        self.right(top + 2, right, self.telemetry.os_name[:max(14, width-64)], self.cyan)
        self.win.hline(top + 3, left, curses.ACS_HLINE, width, self.blue | self.bold)

        tiles = (
            ("CPU", format_value(cpu * 100 if cpu is not None else None, "%"), f"{len(data['loads']) - int('cpu' in data['loads'])} mantıksal işlemci", cpu, self.cyan),
            ("RAM", f"{used / GIB:.1f} / {ram / GIB:.1f} GiB", f"Önbellek  {cache / GIB:.1f} GiB", used / ram if ram else None, self.green),
            ("GPU", format_value(gpu, "%", 0), f"VRAM  {format_value(vram, ' MiB', 0)}", gpu / 100 if gpu is not None else None, self.pink),
            ("AĞ", format_value(speed, " Mbit/s", 0), data["interface_name"] or "Arayüz okunamadı",
             data["received"] / data["network_scale"] if data["received"] is not None else None, self.green),
        )
        for index, tile in enumerate(tiles):
            self.quick(top + 5, left + index * (small + gutter), small, *tile)

        upper = top + 14
        self.box(upper, left, 16, column, "İŞLEMCİ   /   CPU")
        self.box(upper, mid, 16, column, "GRAFİK İŞLEMCİSİ / " + (data["gpu_name"] or "VERİ YOK"))
        self.text(upper + 2, left + 3, "Toplam yük  |  Son 3 dk", self.white)
        cpu_avg, cpu_peak = self.trend("cpu", column - 6)
        cpu_now = format_value(cpu * 100 if cpu is not None else None, "%")
        self.right(upper + 2, left + column - 4, f"Ort. {cpu_avg}%  |  Tepe {cpu_peak}%  |  Şimdi {cpu_now}", self.cyan | self.bold)
        self.graph(upper + 3, left + 3, 4, column - 6, "cpu", self.cyan)
        step = (column - 7) // 4
        threads = sorted((key for key in data["loads"] if key != "cpu"), key=lambda key: int(key[3:]))
        for index, thread in enumerate(threads[:16]):
            load = data["loads"][thread]
            line, group = divmod(index, 4)
            cx, cy = left + 3 + group * step, upper + 9 + line
            self.text(cy, cx, f"{int(thread[3:]):02}", self.white)
            self.bar(cy, cx + 3, max(4, step - 9), load, self.cyan)
            self.right(cy, cx + step - 2, format_value(load * 100 if load is not None else None, "%", 0), self.white)

        self.text(upper + 13, left + 3, f"{self.telemetry.cpu_name}  |  İlk {min(16, len(threads))}/{len(threads)} işlemci", self.white, column - 6)
        self.text(upper + 2, mid + 3, "GPU yükü  |  Son 3 dk", self.white)
        gpu_avg, gpu_peak = self.trend("gpu", column - 6)
        gpu_now = format_value(gpu, "%", 0)
        self.right(upper + 2, right - 3, f"Ort. {gpu_avg}%  |  Tepe {gpu_peak}%  |  Şimdi {gpu_now}", self.pink | self.bold)
        self.graph(upper + 3, mid + 3, 4, column - 6, "gpu", self.pink)
        self.text(upper + 9, mid + 3, "VRAM", self.white)
        self.right(upper + 9, right - 3, f"{format_value(vram, ' MiB', 0)} / {format_value(vram_total, ' MiB', 0)}", self.pink | self.bold)
        self.bar(upper + 10, mid + 3, column - 6, vram / vram_total if vram is not None and vram_total else None, self.pink)
        self.text(upper + 12, mid + 3, f"Sıcaklık  {format_value(temp, ' °C')}    |    Güç  {format_value(power, ' W')}", self.white)

        lower = top + 31
        self.box(lower, left, 16, column, "BELLEK   /   DEPOLAMA")
        self.box(lower, mid, 16, column, "AĞ   /   " + (data["interface_name"] or "ARAYÜZ YOK"))
        self.text(lower + 2, left + 3, "Kullanılan RAM", self.white)
        self.right(lower + 2, left + column - 4, f"{used/GIB:.2f} / {ram/GIB:.2f} GiB", self.green | self.bold)
        self.bar(lower + 3, left + 3, column - 6, used / ram if ram else None, self.green)
        self.text(lower + 5, left + 3, f"Önbellek {cache/GIB:.2f} GiB  |  Swap {data['swap_used']/GIB:.2f} / {data['swap']/GIB:.2f} GiB", self.white)
        self.text(lower + 8, left + 3, f"Dosya sistemi  {data['storage_path']}", self.white, column-30)
        if storage and storage.total:
            self.right(lower + 8, left + column - 4, f"{storage.free/GIB:.1f} GiB boş", self.green | self.bold)
        self.bar(lower + 9, left + 3, column - 6, 1-storage.free/storage.total if storage and storage.total else None, self.green)
        self.text(lower + 11, left + 3,
                  f"Okuma {format_value(data['disk_read'], ' MB/s')}  |  Yazma {format_value(data['disk_write'], ' MB/s')}", self.white)

        for offset, title, key, color, value in ((2, "ALMA  /  RX", "rx", self.green, data["received"]),
                                                  (8, "GÖNDERME  /  TX", "tx", self.cyan, data["sent"])):
            self.text(lower + offset, mid + 3, f"{title}  |  Ölçek {format_value(data['network_scale'], ' Mbit/s', 0)}", self.white)
            self.right(lower + offset, right - 3, format_value(value, " Mbit/s"), color | self.bold)
            self.graph(lower + offset + 1, mid + 3, 3, column - 6, key, color, scale=data["network_scale"])

        if data["interface_name"]:
            _, rx_peak = self.trend("rx", column - 6, 1)
            _, tx_peak = self.trend("tx", column - 6, 1)
            self.text(lower + 14, mid + 3, f"Yakın dönem tepe   RX {rx_peak} / TX {tx_peak} Mbit/s", self.white)

        hero = top + 48
        self.box(hero, left, 11, width, "SİSTEM DURUMU")
        self.text(hero+2, left+3, f"Çalışma süresi  {uptime_label(data['uptime'])}", self.white | self.bold)
        self.right(hero+2, right-3, f"Sistem yükü 1 / 5 / 15 dk   {load_label(data['load'])}", self.white | self.bold)
        self.draw_processes(data, hero+4, left+3, width-6)
        if data["processes"]:
            self.text(hero+9, left+3, f"Okunabilen süreç: {len(data['processes'])}  |  %100 CPU = bir çekirdek",
                      self.white | curses.A_DIM)
        self.text(top + 60, left, "Tab  Sonraki sayfa   |   Q  Çıkış", self.cyan)
        self.right(top + 60, right, "2 sn yenileme", self.white)
        self.win.refresh()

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
        from monitor_hardware import inventory_page

        previous_page = None
        while True:
            started = time.monotonic()
            sample = self.telemetry.sample()
            page = self.cycle.advance()
            if page != previous_page:
                self.scroll = 0
            previous_page = page
            if page == 1:
                self.display(sample)
            else:
                inventory_page(self, page)
            remaining = max(0, 2 - (time.monotonic() - started))
            self.win.timeout(self.cycle.wait_ms(int(remaining * 1000)))
            key = self.win.getch()
            if key in (ord("q"), ord("Q")):
                return
            if key in (ord("1"), ord("2"), ord("3")):
                self.scroll = 0
                self.cycle.manual(int(chr(key)))
            elif key == ord("4"):
                self.scroll = 0
                self.cycle.start_automatic()
            elif key == 9:
                self.scroll = 0
                self.cycle.manual(page % 3 + 1)
            elif page != 1:
                jump = max(1, self.win.getmaxyx()[0] - 8)
                amounts = {curses.KEY_UP: -1, curses.KEY_DOWN: 1, curses.KEY_PPAGE: -jump, curses.KEY_NPAGE: jump}
                if key in amounts:
                    self.cycle.manual(page)
                    self.scroll = max(0, self.scroll + amounts[key])


def main():
    if not sys.platform.startswith("linux"):
        print("Bu izleme paneli Linux üzerinde çalışır.", file=sys.stderr)
        return 1
    if curses is None:
        print("İzleme paneli için Python curses modülü gerekiyor.", file=sys.stderr)
        return 1
    if not sys.stdin.isatty() or not sys.stdout.isatty() or not os.environ.get("TERM"):
        print("İzleme panelini bir Linux konsolunda veya etkileşimli SSH terminalinde açın.", file=sys.stderr)
        return 1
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
