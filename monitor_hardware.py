import curses
import json
import os
import shutil
import time
from textwrap import wrap
from pathlib import Path

from hardware_inventory import inventory

STATE = Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser()
SOURCE = Path(os.environ.get("ORTAKSISTEM_HARDWARE_DATA")
              or STATE / "ortaksistem-monitor" / "inventory.json").expanduser()
UNKNOWN = "Bildirilmedi"
GIB = 1024**3
_LIVE_CACHE = {}


def read(path):
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def data():
    try:
        with SOURCE.open(encoding="utf-8") as stream:
            result = json.load(stream)
            private = os.fstat(stream.fileno()).st_mode & 0o077 == 0
        if isinstance(result, dict):
            return result, private
    except (OSError, ValueError):
        pass

    now = time.monotonic()
    if now >= _LIVE_CACHE.get("expiry", 0):
        _LIVE_CACHE.update(expiry=now + 60, value=inventory())
    return _LIVE_CACHE["value"], False


def records(info, key):
    values = info.get(key)
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def category(info, key):
    value = info.get(key)
    return value if isinstance(value, dict) else {}


def value(item):
    return str(item) if item not in (None, "") else UNKNOWN


def serial(record, key, private):
    return value(record.get(key)) if private else UNKNOWN


def filesystem(path):
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return UNKNOWN
    return f"{usage.total / GIB:.1f} GiB toplam  |  {usage.free / GIB:.1f} GiB boş"


def pcie(gpu, key):
    generation = value(gpu.get(f"pcie.link.gen.{key}"))
    lanes = value(gpu.get(f"pcie.link.width.{key}"))
    return f"Gen {generation} ×{lanes}" if generation != UNKNOWN and lanes != UNKNOWN else UNKNOWN


def hardware_sections(info, private):
    identity = category(info, "identity")
    board = " ".join(part for part in map(value, (identity.get("board_vendor"), identity.get("board_name")))
                     if part != UNKNOWN)
    system = [
        ("Anakart", value(board), "accent"), ("Revizyon", value(identity.get("board_version")), ""),
        ("Anakart seri no", serial(identity, "board_serial", private), "serial"),
        ("Sistem modeli", value(identity.get("product_name")), ""),
        ("Sistem seri no", serial(identity, "product_serial", private), "serial"),
        ("Kasa seri no", serial(identity, "chassis_serial", private), "serial"),
        ("BIOS sürümü", value(identity.get("bios_version")), ""),
        ("BIOS tarihi", value(identity.get("bios_date")), ""),
        ("Önyükleme", value(identity.get("boot")), ""),
        ("Secure Boot", value(identity.get("secure_boot")), ""),
        ("Linux çekirdeği", value(identity.get("kernel")), ""),
    ]

    cpu = category(info, "cpu")
    processors = [(label, value(cpu.get(key)), "") for label, key in (
        ("İşlemci modeli", "Model name"), ("Mimari", "Architecture"), ("Soket", "Socket Designation"),
        ("Fiziksel çekirdek/soket", "Core(s) per socket"), ("Mantıksal işlemci", "CPU(s)"),
        ("İzlek / çekirdek", "Thread(s) per core"), ("Azami MHz", "CPU max MHz"),
        ("L2 önbellek", "L2 cache"), ("L3 önbellek", "L3 cache"),
    )]
    processors.append(("İşlemci seri no", serial(cpu, "Serial Number", private), "serial"))

    dimms = records(info, "dimms")
    count = sum(value(dimm.get("Size")) != UNKNOWN for dimm in dimms)
    memory = [
        ("Takılı modül", f"{count} / {len(dimms)}" if dimms else UNKNOWN, "accent"),
    ]
    for index, dimm in enumerate(dimms, 1):
        location = value(dimm.get("Locator")) if dimm.get("Locator") else f"Yuva {index}"
        size = value(dimm.get("Size"))
        if size == UNKNOWN:
            memory.append((location, "Boş veya bildirilmedi", ""))
            continue
        memory.append((location, f"{size} {value(dimm.get('Type'))}", "accent"))
        memory.append(("Modül / etkin hız",
                       f"{value(dimm.get('Speed'))} / {value(dimm.get('Configured Memory Speed'))}", ""))
        memory.append(("Parça no", value(dimm.get("Part Number")), ""))
        memory.append(("Modül seri no", serial(dimm, "Serial Number", private), "serial"))

    graphics = []
    for gpu in records(info, "gpus"):
        vram = value(gpu.get("memory.total"))
        graphics.extend((
            ("GPU modeli", value(gpu.get("name")), "accent"),
            ("GPU seri no", serial(gpu, "Serial Number", private), "serial"),
            ("Üretici / kart", value(gpu.get("subsystem")), ""),
            ("VBIOS", value(gpu.get("vbios_version")), ""),
            ("Sürücü sürümü", value(gpu.get("driver_version")), ""),
            ("VRAM", f"{vram} MiB" if vram != UNKNOWN else UNKNOWN, ""),
            ("PCI adresi", value(gpu.get("pci.bus_id")), ""),
            ("PCIe anlık", pcie(gpu, "current"), ""),
            ("PCIe üst sınır", pcie(gpu, "max"), ""),
        ))
    if not graphics:
        graphics.append(("GPU modeli", UNKNOWN, ""))

    storage = [("Sistem /", filesystem(Path("/")), "")]
    for disk in records(info, "disks"):
        size = disk.get("size")
        capacity = f"{size / 1e9:.1f} GB / {size / GIB:.1f} GiB" if isinstance(size, (int, float)) and size > 0 else UNKNOWN
        storage.extend((
            ("/dev/" + value(disk.get("name")), value(disk.get("model")), "accent"),
            ("Kapasite / taşıma", f"{capacity}  |  {value(disk.get('transport'))}", ""),
            ("Aygıt yazılımı", value(disk.get("revision")), ""),
            ("Disk seri no", serial(disk, "serial", private), "serial"),
        ))

    network = []
    for nic in records(info, "interfaces"):
        name = value(nic.get("name"))
        interface = Path("/sys/class/net") / Path(name).name
        link_state = read(interface / "operstate") if name != UNKNOWN else ""
        speed = read(interface / "speed") if link_state == "up" else ""
        if speed.isdecimal() and int(speed) > 0:
            state = f"{speed} Mbit/sn"
        elif link_state == "up":
            state = "Bağlı"
        elif link_state in {"down", "lowerlayerdown", "dormant", "notpresent"}:
            state = "Bağlı değil"
        else:
            state = UNKNOWN
        kind = "Wi-Fi" if nic.get("wireless") else "Ethernet"
        model = value(nic.get("model")).removeprefix("Ethernet controller [0200]: ")
        network.extend((
            (name, f"{kind}  |  {state}", "accent"),
            ("Ağ aygıtı", model, ""),
            ("Sürücü", value(nic.get("driver")), ""),
            ("Adaptör seri no", serial(nic, "serial", private), "serial"),
        ))
    if not network:
        network.append(("Ağ adaptörü", UNKNOWN, ""))

    return [
        ("SİSTEM / ANAKART", system), ("İŞLEMCİ / CPU", processors),
        ("BELLEK / RAM YUVALARI", memory), ("EKRAN KARTI / GPU", graphics),
        ("DEPOLAMA / DİSKLER", storage), ("AĞ / ADAPTÖRLER", network),
    ]


def device_sections(info, private):
    pci = category(info, "pci")
    pcie_devices = [(str(address), value(description), "accent") for address, description in pci.items()]
    usb = []
    usb_devices = records(info, "usb")
    for device in usb_devices:
        speed = value(device.get("speed"))
        usb.extend((
            (value(device.get("bus")), value(device.get("model")), "accent"),
            ("Kimlik", value(device.get("id")), ""),
            ("Üretici", value(device.get("vendor")), ""),
            ("Bağlantı", f"{speed} Mbit/sn" if speed != UNKNOWN else UNKNOWN, ""),
            ("USB seri no", serial(device, "serial", private), "serial"),
        ))
    return [
        (f"PCI / PCIe  |  {len(pci)} aygıt", pcie_devices or [("PCI aygıtı", UNKNOWN, "")]),
        (f"USB  |  {len(usb_devices)} aygıt", usb or [("USB aygıtı", UNKNOWN, "")]),
    ]


def style(ui, tone):
    return {"accent": ui.cyan | ui.bold, "serial": ui.pink}.get(tone, ui.white)


def wrapped_entries(entries, width):
    result = []
    for label, detail, tone in entries:
        for index, line in enumerate(wrap(detail, width) or [""]):
            result.append((label if index == 0 else "", line, tone))
    return result


def compact_page(ui, title, sections, rows, cols):
    ui.text(0, 1, f"Ortaksistem Os Panel  |  {title}", ui.cyan | ui.bold)
    if rows < 6 or cols < 22:
        return
    content_y = ui.navigation(2, 1) + 2
    height = rows - content_y - 2
    if height < 1:
        return

    label_width = min(22, max(8, (cols - 5) // 3))
    detail_x = 3 + label_width
    detail_width = cols - detail_x - 1
    entries = []
    for title, items in sections:
        entries.append((title, "", "accent"))
        entries.extend(wrapped_entries(items, detail_width))
        entries.append(("", "", ""))
    if entries:
        entries.pop()
    scroll = min(max(0, getattr(ui, "scroll", 0)), max(0, len(entries) - height))
    ui.scroll = scroll
    for row, (label, detail, tone) in enumerate(entries[scroll:scroll + height], content_y):
        if detail:
            ui.text(row, 2, label, ui.white, label_width)
            ui.text(row, detail_x, detail, style(ui, tone), detail_width)
        else:
            ui.text(row, 2, label, style(ui, tone), cols - 3)
    exit_label = "Q Çıkış"
    ui.text(rows - 2, 1, f"↑/↓ Kaydır  |  {min(scroll + 1, len(entries))}–{min(scroll + height, len(entries))}/{len(entries)}",
            ui.cyan, cols - len(exit_label) - 3)
    ui.right(rows - 2, cols - 2, exit_label, ui.cyan)


def wide_page(ui, title, sections, page, info, rows, cols):
    width = min(192, cols - 10)
    width -= (width - 12) % 4
    height = min(61, rows - 2)
    left, top = (cols - width) // 2, (rows - height) // 2
    right, footer = left + width - 1, top + height - 1
    column = (width - 4) // 2

    measurement = f"Ölçüm  {value(info.get('updated'))[:40]}"
    ui.text(top, left, f"Ortaksistem Os Panel   /   {title}", ui.cyan | ui.bold, width - len(measurement) - 2)
    ui.right(top, right, measurement, ui.white | ui.bold)
    divider = ui.navigation(top + 2, left) + 1
    ui.win.hline(divider, left, curses.ACS_HLINE, width, ui.blue | ui.bold)

    first_box = divider + 2
    section_rows = (len(sections) + 1) // 2
    box_height = min(16 if page == 2 else 50, (footer - first_box - section_rows) // section_rows)
    page_height = box_height - 3
    detail_width = column - 29
    sections = [(heading, wrapped_entries(entries, detail_width)) for heading, entries in sections]
    maximum = max(0, max((len(entries) for _, entries in sections), default=0) - page_height)
    scroll = min(max(0, getattr(ui, "scroll", 0)), maximum)
    ui.scroll = scroll
    for index, (heading, entries) in enumerate(sections):
        y = first_box + (index // 2) * (box_height + 1)
        x = left + index % 2 * (column + 4)
        ui.box(y, x, box_height, column, heading)
        offset = min(scroll, max(0, len(entries) - page_height))
        for row, (label, detail, tone) in enumerate(entries[offset:offset + page_height], y + 2):
            ui.text(row, x + 3, label, ui.white, 22)
            ui.text(row, x + 26, detail, style(ui, tone), detail_width)

    ui.text(footer, left, "Tab  Sonraki görünüm  |  ↑/↓ Kaydır", ui.cyan)
    ui.right(footer, right, "Erişilemeyen alanlar: Bildirilmedi  |  Q Çıkış", ui.white)


def inventory_page(ui, page):
    info, private = data()
    ui.win.erase()
    rows, cols = ui.win.getmaxyx()
    title = "DONANIM ENVANTERİ" if page == 2 else "PCI / USB AYGITLARI"
    sections = hardware_sections(info, private) if page == 2 else device_sections(info, private)
    if rows < 48 or cols < 156:
        compact_page(ui, title, sections, rows, cols)
    else:
        wide_page(ui, title, sections, page, info, rows, cols)
    ui.win.refresh()
