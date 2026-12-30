#!/usr/bin/env bash
set -euo pipefail

usage() {
  printf '%s\n' 'Kullanım: bash install.sh [--system [--auto-update|--no-auto-update]]' \
    'Varsayılan hedef: ~/.local. Sistem geneli hedef: /usr/local.'
}

auto_mode=keep
system_install=0
case "${1:-}" in
  -h|--help)
    usage
    exit 0
    ;;
  --system)
    if (( EUID != 0 )); then
      printf '%s\n' '--system için yönetici yetkisi gerekiyor.' >&2
      exit 1
    fi
    if (( $# > 2 )); then usage >&2; exit 2; fi
    case "${2:-}" in
      "") ;;
      --auto-update) auto_mode=enable ;;
      --no-auto-update) auto_mode=disable ;;
      *) usage >&2; exit 2 ;;
    esac
    prefix=/usr/local
    system_install=1
    ;;
  "")
    if (( $# != 0 )); then usage >&2; exit 2; fi
    prefix="$HOME/.local"
    ;;
  *) usage >&2; exit 2 ;;
esac

if [[ $(uname -s) != Linux ]]; then
  printf '%s\n' 'Bu kurulum betiği Linux üzerinde çalışır.' >&2
  exit 1
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
files=(monitor.py monitor_cycle.py monitor_hardware.py hardware_inventory.py monitor_features.py
       monitor_health.py monitor_updates.py monitor_servers.py monitor_services.py monitor_report.py VERSION)
for file in "${files[@]}"; do
  if [[ ! -f "$source_dir/$file" ]]; then
    printf 'Eksik kaynak dosyası: %s\n' "$file" >&2
    exit 1
  fi
done
release_version=$(<"$source_dir/VERSION")
if [[ ! $release_version =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
  printf '%s\n' 'Paket sürümü geçersiz.' >&2
  exit 1
fi

python_path=
for interpreter in python3 python3.14 python3.13 python3.12 python3.11 python3.10 python3.9; do
  if ! command -v "$interpreter" >/dev/null 2>&1; then continue; fi
  if candidate=$("$interpreter" -c 'import curses, os, sys; sys.exit(1) if sys.version_info < (3, 9) else print(os.path.abspath(sys.executable))' 2>/dev/null); then
    python_path=$candidate
    break
  fi
done
if [[ -z "$python_path" ]]; then
  printf '%s\n' 'Python 3.9 veya üzeri ve curses modülü gerekiyor.' >&2
  exit 1
fi

library="$prefix/lib/ortaksistem-monitor"
bin="$prefix/bin"
commands=(os ortaksistem-monitor ortaksistem-hardware-inventory)
for name in "${commands[@]}"; do
  path="$bin/$name"
  if [[ -e "$path" || -L "$path" ]]; then
    if [[ ! -f "$path" ]] || ! grep -Fxq '# ORTAKSISTEM OS launcher' "$path"; then
      printf 'Var olan komut korunuyor: %s\n' "$path" >&2
      exit 1
    fi
  fi
done
if [[ -e "$library/current" && ! -L "$library/current" ]]; then
  printf 'Kurulum yolu mevcut bir dizin: %s/current\n' "$library" >&2
  exit 1
fi

timer=ortaksistem-os-update.timer
updater="$bin/os-update"
updater_marker='# ORTAKSISTEM OS updater'
install_updater=0
if (( system_install )); then
  if [[ "$auto_mode" == enable ]] || { [[ -f "$updater" ]] && grep -Fxq "$updater_marker" "$updater"; }; then
    install_updater=1
  fi
  if (( install_updater )); then
    if [[ -e "$updater" || -L "$updater" ]]; then
      if [[ ! -f "$updater" ]] || ! grep -Fxq "$updater_marker" "$updater"; then
        printf 'Var olan komut korunuyor: %s\n' "$updater" >&2
        exit 1
      fi
    fi
    for file in os-update update_allowed_signers; do
      if [[ ! -s "$source_dir/$file" ]]; then
        printf 'Eksik güncelleme dosyası: %s\n' "$file" >&2
        exit 1
      fi
    done
  fi
  if [[ "$auto_mode" != keep ]] && { [[ ! -d /run/systemd/system ]] || ! command -v systemctl >/dev/null 2>&1; }; then
    printf '%s\n' 'Otomatik güncelleme ayarları çalışan bir systemd gerektiriyor.' >&2
    exit 1
  fi
  if [[ "$auto_mode" == enable ]]; then
    if ! command -v git >/dev/null 2>&1 || ! command -v ssh-keygen >/dev/null 2>&1; then
      printf '%s\n' 'Otomatik güncelleme için Git ve OpenSSH araçlarını kurun.' >&2
      exit 1
    fi
    git_version=$(git version)
    if [[ ! $git_version =~ ^git\ version\ ([0-9]+)\.([0-9]+) ]] ||
       (( BASH_REMATCH[1] < 2 || (BASH_REMATCH[1] == 2 && BASH_REMATCH[2] < 34) )); then
      printf '%s\n' 'Otomatik güncelleme için Git 2.34 veya üzeri gerekiyor.' >&2
      exit 1
    fi
    for file in ortaksistem-os-update.service "$timer"; do
      if [[ ! -s "$source_dir/systemd/$file" ]]; then
        printf 'Eksik systemd dosyası: %s\n' "$file" >&2
        exit 1
      fi
    done
  fi
fi

install -d -m 0755 "$library" "$library/releases" "$bin"
exec 9>"$library/.install.lock"
flock -x 9
if [[ -n ${ORTAKSISTEM_UPDATE_FROM:-} ]]; then
  if (( ! system_install )) || [[ ! -f "$library/current/VERSION" ]] ||
     [[ $(<"$library/current/VERSION") != "$ORTAKSISTEM_UPDATE_FROM" ]]; then
    printf '%s\n' 'Kurulu sürüm değişti. Otomatik güncelleme durduruldu.' >&2
    exit 1
  fi
fi

release_dir=$(mktemp -d "$library/releases/$release_version.XXXXXXXX")
scratch=$(mktemp -d "$library/.install.XXXXXXXX")
published=0
cleanup() {
  if (( ! published )); then
    find "$release_dir" -depth -delete
  fi
  find "$scratch" -depth -delete
}
trap cleanup EXIT

for file in "${files[@]}"; do
  install -m 0644 "$source_dir/$file" "$release_dir/$file"
done
ln -s -- "$python_path" "$release_dir/python"
"$python_path" - "$release_dir" <<'PY'
from pathlib import Path
import sys

for source in Path(sys.argv[1]).glob("*.py"):
    compile(source.read_bytes(), str(source), "exec")
PY
chmod 755 "$release_dir"

cat > "$scratch/launcher" <<'LAUNCHER'
#!/bin/sh
# ORTAKSISTEM OS launcher
set -eu
bin_dir=$(CDPATH= cd -P "$(dirname -- "$0")" && pwd -P)
library="$bin_dir/../lib/ortaksistem-monitor"
if [ -d "$library/current" ]; then
  library=$(CDPATH= cd -P "$library/current" && pwd -P)
fi
case "${0##*/}" in
  os|ortaksistem-monitor) entry=monitor.py ;;
  ortaksistem-hardware-inventory) entry=hardware_inventory.py ;;
  *) exit 2 ;;
esac
exec "$library/python" "$library/$entry" "$@"
LAUNCHER

publish_file() {
  local source=$1 destination=$2 mode=$3 temporary
  temporary=$(mktemp "${destination%/*}/.ortaksistem-install.XXXXXXXX")
  if ! install -m "$mode" "$source" "$temporary" || ! mv -Tf -- "$temporary" "$destination"; then
    rm -f -- "$temporary"
    return 1
  fi
}

for name in "${commands[@]}"; do
  publish_file "$scratch/launcher" "$bin/$name" 0755
done
if (( install_updater )); then
  publish_file "$source_dir/os-update" "$updater" 0755
  publish_file "$source_dir/update_allowed_signers" "$library/update_allowed_signers" 0644
fi
ln -s -- "releases/${release_dir##*/}" "$scratch/current"
mv -Tf -- "$scratch/current" "$library/current"
published=1
case "$auto_mode" in
  enable)
    publish_file "$source_dir/systemd/ortaksistem-os-update.service" /etc/systemd/system/ortaksistem-os-update.service 0644
    publish_file "$source_dir/systemd/$timer" "/etc/systemd/system/$timer" 0644
    systemctl daemon-reload
    systemctl enable --now "$timer"
    ;;
  disable)
    if [[ -f "/etc/systemd/system/$timer" ]]; then
      systemctl disable --now "$timer"
    fi
    ;;
esac
printf 'Ortaksistem Os Panel %s: %s/os\n' "$release_version" "$bin"
printf 'Envanter aracı: %s/ortaksistem-hardware-inventory\n' "$bin"
