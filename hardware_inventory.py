#!/usr/bin/env python3
"""Collect a local, private Linux hardware inventory for the monitor."""

import argparse
import csv
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path


UNKNOWN = "Bildirilmedi"
DMI = Path("/sys/class/dmi/id")
PCI = Path("/sys/bus/pci/devices")
USB = Path("/sys/bus/usb/devices")
NET = Path("/sys/class/net")
DRM = Path("/sys/class/drm")
BLOCK = Path("/sys/class/block")
EMPTY = {
    "", "-", "none", "n/a", "[n/a]", "[not supported]", "not supported",
    "not available", "not applicable", "not specified", "not provided",
    "unknown", "default string", "to be filled by o.e.m.",
    "system serial number", "baseboard serial number", "chassis serial number",
    "no module installed",
}
IDENTITY_FIELDS = (
    "sys_vendor", "product_name", "product_version", "board_vendor", "board_name",
    "board_version", "chassis_vendor", "bios_vendor", "bios_version", "bios_date",
)
CPU_FIELDS = (
    "Model name", "Architecture", "CPU(s)", "Socket(s)", "Core(s) per socket",
    "Thread(s) per core", "CPU max MHz", "L1d cache", "L1i cache", "L2 cache", "L3 cache",
)
DIMM_FIELDS = (
    "Locator", "Bank Locator", "Size", "Type", "Speed", "Configured Memory Speed",
    "Manufacturer", "Part Number", "Serial Number",
)
GPU_FIELDS = (
    "name", "driver_version", "memory.total", "pcie.link.gen.current",
    "pcie.link.gen.max", "pcie.link.width.current", "pcie.link.width.max",
    "pci.bus_id", "vbios_version",
)
PCIE_GENERATIONS = {"2.5": "1", "5": "2", "8": "3", "16": "4", "32": "5", "64": "6", "128": "7"}


def read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def run(*args):
    try:
        result = subprocess.run(
            args, capture_output=True, encoding="utf-8", errors="replace", timeout=5,
            env={**os.environ, "LC_ALL": "C"}, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def clean(value):
    text = " ".join(str(value if value is not None else "").split())
    text = "".join(character for character in text if character.isprintable())
    return UNKNOWN if text.casefold() in EMPTY else text


def serial(value):
    text = clean(value)
    return UNKNOWN if re.fullmatch(r"(?:0x)?0+", text, re.IGNORECASE) else text


def read_serial(path, include_serials):
    return serial(read(path)) if include_serials else UNKNOWN


def json_list(text, key):
    try:
        values = json.loads(text).get(key, [])
    except (AttributeError, ValueError, TypeError):
        return []
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def dmi_records(kind, fields, include_serials):
    allowed = set(fields)
    if not include_serials:
        allowed.discard("Serial Number")
    records = []
    for block in re.split(r"\n\s*\n", run("dmidecode", "--type", str(kind))):
        entry = {}
        for line in block.splitlines():
            if not line.startswith("\t"):
                continue
            key, separator, value = line.strip().partition(":")
            if separator and key in allowed:
                entry[key] = serial(value) if key == "Serial Number" else clean(value)
        if entry:
            records.append({key: entry.get(key, UNKNOWN) for key in fields})
    return records


def system_identity(include_serials):
    values = {key: clean(read(DMI / key)) for key in IDENTITY_FIELDS}
    for key in ("product_serial", "board_serial", "chassis_serial"):
        values[key] = read_serial(DMI / key, include_serials)
    efi = Path("/sys/firmware/efi").is_dir()
    secure_boot = run("mokutil", "--sb-state").casefold() if efi else ""
    values.update(
        boot="UEFI" if efi else "Legacy BIOS",
        secure_boot="Açık" if "enabled" in secure_boot else "Kapalı" if "disabled" in secure_boot else UNKNOWN,
        kernel=clean(platform.release()),
    )
    return values


def cpu_inventory(include_serials):
    result = {key: UNKNOWN for key in CPU_FIELDS}
    for item in json_list(run("lscpu", "--json"), "lscpu"):
        field = str(item.get("field") or "").rstrip(":")
        if field in result:
            result[field] = clean(item.get("data"))

    if result["Architecture"] == UNKNOWN:
        result["Architecture"] = clean(platform.machine())
    if result["CPU(s)"] == UNKNOWN:
        result["CPU(s)"] = clean(os.cpu_count())
    if result["Model name"] == UNKNOWN:
        for line in read("/proc/cpuinfo").splitlines():
            key, _, value = line.partition(":")
            if key.strip() in ("model name", "Hardware", "Processor") and value.strip():
                result["Model name"] = clean(value)
                break

    sockets = dmi_records(4, ("Serial Number", "Socket Designation"), include_serials)
    result.update(sockets[0] if sockets else {"Serial Number": UNKNOWN, "Socket Designation": UNKNOWN})
    return result


def pci_inventory():
    result = {}
    for line in run("lspci", "-Dnn").splitlines():
        address, separator, description = line.partition(" ")
        if separator:
            result[address.lower()] = clean(description)
    if result:
        return result
    for device in sorted(PCI.glob("*")):
        vendor, product, category = (read(device / name) for name in ("vendor", "device", "class"))
        if vendor and product:
            result[device.name] = clean(f"PCI sınıfı {category} [{vendor}:{product}]")
    return result


def pcie_generation(value):
    match = re.match(r"(\d+(?:\.\d+)?)\s+GT/s", value)
    if not match:
        return UNKNOWN
    return PCIE_GENERATIONS.get(match[1].rstrip("0").rstrip(".") if "." in match[1] else match[1], UNKNOWN)


def driver_name(device):
    link = device / "driver"
    return link.resolve().name if link.is_symlink() else UNKNOWN


def graphics_inventory(pci, include_serials):
    records = []
    nv_rows = run("nvidia-smi", "--query-gpu=" + ",".join(GPU_FIELDS), "--format=csv,noheader,nounits")
    nv_serials = (
        run("nvidia-smi", "--query-gpu=serial", "--format=csv,noheader,nounits").splitlines()
        if include_serials and nv_rows else []
    )
    seen = set()
    for index, row in enumerate(csv.reader(nv_rows.splitlines())):
        if len(row) != len(GPU_FIELDS):
            continue
        item = {key: clean(value) for key, value in zip(GPU_FIELDS, row)}
        bdf = item["pci.bus_id"].lower()[-12:]
        seen.add(bdf)
        subsystem = next(
            (line.partition(":")[2] for line in run("lspci", "-Dnnv", "-s", bdf).splitlines()
             if line.strip().startswith("Subsystem:")), "",
        ) if bdf in pci else ""
        item["subsystem"] = clean(subsystem)
        item["Serial Number"] = serial(nv_serials[index]) if index < len(nv_serials) else UNKNOWN
        records.append(item)

    candidates = {device.resolve() for device in PCI.glob("*") if read(device / "class").startswith("0x03")}
    candidates.update(
        (card / "device").resolve() for card in DRM.glob("card*")
        if re.fullmatch(r"card\d+", card.name) and (card / "device").exists()
    )
    for device in sorted(candidates):
        if device.name in seen or not device.exists():
            continue
        name = pci.get(device.name) or read(device / "product_name")
        if not name:
            name = driver_name(device)
        vram = integer(read(device / "mem_info_vram_total"))
        result = dict.fromkeys(GPU_FIELDS, UNKNOWN)
        result.update({
            "name": clean(name),
            "driver_version": clean(read(device / "driver/module/version")),
            "memory.total": str(vram // (1024 * 1024)) if vram else UNKNOWN,
            "pcie.link.gen.current": pcie_generation(read(device / "current_link_speed")),
            "pcie.link.gen.max": pcie_generation(read(device / "max_link_speed")),
            "pcie.link.width.current": clean(read(device / "current_link_width")),
            "pcie.link.width.max": clean(read(device / "max_link_width")),
            "pci.bus_id": device.name if device.name in pci else UNKNOWN,
            "vbios_version": clean(read(device / "vbios_version")),
            "subsystem": clean(read(device / "subsystem_device")),
            "Serial Number": read_serial(device / "serial", include_serials),
        })
        records.append(result)
    return records


def disk_inventory(include_serials):
    fields = "NAME,TYPE,MODEL,SIZE,TRAN,REV"
    if include_serials:
        fields += ",SERIAL"
    records = []
    for item in json_list(run("lsblk", "--json", "--bytes", "--nodeps", "--output", fields), "blockdevices"):
        if item.get("type") != "disk":
            continue
        records.append({
            "name": clean(item.get("name")), "model": clean(item.get("model")),
            "serial": serial(item.get("serial")) if include_serials else UNKNOWN,
            "size": max(0, integer(item.get("size"))), "transport": clean(item.get("tran")),
            "revision": clean(item.get("rev")),
        })
    if records:
        return records
    for device in sorted(BLOCK.glob("*")):
        if (device / "partition").exists() or not (device / "device").exists():
            continue
        physical = device / "device"
        records.append({
            "name": clean(device.name), "model": clean(read(physical / "model")),
            "serial": read_serial(physical / "serial", include_serials),
            "size": max(0, integer(read(device / "size"))) * 512,
            "transport": "nvme" if device.name.startswith("nvme") else UNKNOWN,
            "revision": clean(read(physical / "rev") or read(physical / "firmware_rev")),
        })
    return records


def usb_labels():
    result = {}
    for line in run("lsusb").splitlines():
        match = re.search(r"\bID ([\da-fA-F]{4}:[\da-fA-F]{4})\s+(.+)", line)
        if match:
            result[match[1].lower()] = clean(match[2])
    return result


def usb_id(device):
    vendor, product = (read(device / name) for name in ("idVendor", "idProduct"))
    return f"{vendor}:{product}".lower() if vendor and product else ""


def usb_inventory(labels, include_serials):
    records = []
    for device in sorted(USB.glob("*")):
        identifier = usb_id(device)
        if identifier:
            records.append({
                "bus": device.name, "id": identifier,
                "model": labels.get(identifier) or clean(read(device / "product")),
                "vendor": clean(read(device / "manufacturer")),
                "serial": read_serial(device / "serial", include_serials),
                "speed": clean(read(device / "speed")),
            })
    return records


def network_inventory(pci, labels, include_serials):
    records = []
    for interface in sorted(NET.glob("*")):
        device = interface / "device"
        if not device.exists():
            continue
        physical = device.resolve()
        parents = (physical, *physical.parents)
        usb_device = next((parent for parent in parents if usb_id(parent)), None)
        if usb_device is None:
            model = pci.get(physical.name) or clean(driver_name(physical))
            serial_path = physical / "serial"
        else:
            model = labels.get(usb_id(usb_device)) or clean(read(usb_device / "product"))
            serial_path = usb_device / "serial"
        records.append({
            "name": interface.name, "model": model, "driver": driver_name(physical),
            "serial": read_serial(serial_path, include_serials),
            "wireless": (interface / "wireless").exists() or (interface / "phy80211").exists()
            or interface.name.startswith("wl"),
        })
    return records


def inventory(include_serials=False):
    pci = pci_inventory()
    labels = usb_labels()
    return {
        "updated": time.strftime("%d.%m.%Y %H:%M:%S"),
        "identity": system_identity(include_serials),
        "cpu": cpu_inventory(include_serials),
        "dimms": dmi_records(17, DIMM_FIELDS, include_serials),
        "gpus": graphics_inventory(pci, include_serials),
        "disks": disk_inventory(include_serials),
        "usb": usb_inventory(labels, include_serials),
        "pci": pci,
        "interfaces": network_inventory(pci, labels, include_serials),
    }


def save_private(output, record):
    candidate = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=output.parent, prefix=".ortaksistem-", delete=False,
        ) as temporary:
            candidate = Path(temporary.name)
            if os.name == "posix":
                os.fchmod(temporary.fileno(), 0o600)
            json.dump(record, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        candidate.replace(output)
    finally:
        if candidate is not None:
            candidate.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description="Linux donanım envanterini yerel bir JSON dosyasına kaydet.")
    parser.add_argument("--output", type=Path, required=True, metavar="DOSYA")
    parser.add_argument("--include-serials", action="store_true", help="Varsa cihaz seri numaralarını dosyaya ekle.")
    arguments = parser.parse_args()
    if not sys.platform.startswith("linux"):
        parser.error("Donanım envanteri yalnızca Linux üzerinde çalışır.")
    try:
        save_private(arguments.output.expanduser(), inventory(arguments.include_serials))
    except OSError:
        print("Envanter yazılamadı. Hedef dizini ve yazma izinlerini kontrol edin.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
