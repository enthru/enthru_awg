#!/bin/bash
# Загрузить битстрим AWG и запустить веб-интерфейс (на плате, от root).
#   sudo /opt/enthru_awg/start.sh [--port 8080]
set -e
dir=$(cd "$(dirname "$0")" && pwd)
bit=${AWG_BIT:-$dir/awg.bit.bin}

pkill -f "$dir/web.py" 2>/dev/null || true
fpgautil -b "$bit"
exec python3 "$dir/web.py" "$@"
