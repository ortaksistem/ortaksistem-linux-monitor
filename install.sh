#!/usr/bin/env bash
set -euo pipefail

usage() { printf '%s\n' 'Kullanım: bash install.sh [--system]' 'Varsayılan hedef: ~/.local. Sistem geneli hedef: /usr/local.'; }

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  --system)
    if (( EUID != 0 )); then
      printf '%s\n' '--system için yönetici yetkisi gerekiyor.' >&2
      exit 1
    fi
    prefix=/usr/local
    ;;
  "") prefix="$HOME/.local" ;;
  *) usage >&2; exit 2 ;;
esac
if (( $# > 1 )); then usage >&2; exit 2; fi

if [[ $(uname -s) != Linux ]]; then
  printf '%s\n' 'Bu kurulum betiği Linux üzerinde çalışır.' >&2
  exit 1
fi

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
files=(monitor.py monitor_cycle.py monitor_hardware.py hardware_inventory.py monitor_features.py
       monitor_health.py monitor_updates.py monitor_servers.py monitor_services.py monitor_report.py)
for file in "${files[@]}"; do
  if [[ ! -f "$source_dir/$file" ]]; then
    printf 'Eksik kaynak dosyası: %s\n' "$file" >&2
    exit 1
  fi
done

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
if [[ -e "$bin/os" || -L "$bin/os" ]]; then
  if [[ ! -f "$bin/os" ]] || ! grep -Fxq '# ORTAKSISTEM OS launcher' "$bin/os"; then
    printf 'Var olan komut korunuyor: %s/os\n' "$bin" >&2
    exit 1
  fi
fi
install -d -m 0755 "$library" "$bin"
for file in "${files[@]}"; do
  install -m 0644 "$source_dir/$file" "$library/$file"
done
ln -sfn -- "$python_path" "$library/python"

launcher=$(mktemp)
trap 'rm -f -- "$launcher"' EXIT
cat > "$launcher" <<'LAUNCHER'
#!/bin/sh
# ORTAKSISTEM OS launcher
set -eu
bin_dir=$(CDPATH= cd -P "$(dirname -- "$0")" && pwd -P)
library="$bin_dir/../lib/ortaksistem-monitor"
case "${0##*/}" in
  os|ortaksistem-monitor) entry=monitor.py ;;
  ortaksistem-hardware-inventory) entry=hardware_inventory.py ;;
  *) exit 2 ;;
esac
exec "$library/python" "$library/$entry" "$@"
LAUNCHER
install -m 0755 "$launcher" "$bin/os"
install -m 0755 "$launcher" "$bin/ortaksistem-monitor"
install -m 0755 "$launcher" "$bin/ortaksistem-hardware-inventory"
printf 'Ortaksistem Os Panel: %s/os\n' "$bin"
printf 'Envanter aracı: %s/ortaksistem-hardware-inventory\n' "$bin"
