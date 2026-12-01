#!/bin/bash
# watch.sh — auto-sync on file changes
#
# 啟動時 → gen-index.py 產生 www/index.html（不進版控，新 clone 或重啟後靠這一步才有導覽頁）
# README.md 變更 → gen-index.py → www/index.html 自動更新
# Caddyfile 變更 → caddy reload
#
# 需求: inotify-tools (apt install inotify-tools)
# 正式由 deploy/gateway-watch.service 執行；手動除錯可前景跑 ./watch.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
README="$(realpath "$SCRIPT_DIR/../README.md")"
CADDYFILE="$SCRIPT_DIR/Caddyfile"

if ! command -v inotifywait &>/dev/null; then
  echo "Error: inotifywait not found. Install with: apt install inotify-tools" >&2
  exit 1
fi

# 產生失敗只記 log 不退出：watcher 還要負責 Caddyfile reload
python3 "$SCRIPT_DIR/gen-index.py" \
  || echo "[watch] startup gen-index.py failed; nav page may be missing or stale" >&2

echo "[watch] Started. Watching:"
echo "  $README"
echo "  $CADDYFILE"

README_DIR="$(dirname "$README")"
CADDYFILE_DIR="$(dirname "$CADDYFILE")"

inotifywait -m -e close_write -e moved_to --format '%w%f' \
  "$README_DIR" "$CADDYFILE_DIR" 2>/dev/null \
| while IFS= read -r changed; do
    if [[ "$changed" == "$README" ]]; then
      echo "[watch] README.md changed → regenerating index.html + service registry"
      python3 "$SCRIPT_DIR/gen-index.py" \
        && python3 "$SCRIPT_DIR/gen-service-registry.py" \
        && echo "[watch] Done."
    elif [[ "$changed" == "$CADDYFILE" ]]; then
      echo "[watch] Caddyfile changed → caddy reload + service registry"
      caddy reload --config "$CADDYFILE" \
        && python3 "$SCRIPT_DIR/gen-service-registry.py" \
        && echo "[watch] Done."
    fi
done
