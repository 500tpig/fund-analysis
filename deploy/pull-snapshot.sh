#!/usr/bin/env bash
# 把生产各 SQLite 库的一致性只读副本拉到本机 data/prod-snapshot/，供本机理财分析读取。
# 服务器端用 backup.py 生成快照（不复制活跃 WAL），下载后删除服务器临时文件；不改动生产库和本地其他库。
# 用法：deploy/pull-snapshot.sh
set -euo pipefail

host=${FUND_ANALYSIS_DEPLOY_HOST:-ocvps}
repo=$(git rev-parse --show-toplevel)
target="$repo/data/prod-snapshot"
stamp=$(date +%Y%m%d-%H%M%S)
staging="$target/.incoming-$stamp"
mkdir -p "$target"
chmod 700 "$target"
mkdir -m 700 "$staging"
trap 'rm -rf -- "$staging"' EXIT

pulled=()
for name in fund_analysis portfolio_analysis fund_dossiers simulation; do
    remote="/var/lib/fund-analysis/backups/snapshot-$stamp-$name.db"
    # 库尚未创建时跳过；快照生成后 xz 压缩下载（链路较慢，主库约压到 1/20），再删除服务器临时副本。
    if ! ssh -n "$host" "sudo -n test -f /var/lib/fund-analysis/$name.db"; then
        echo "跳过 $name.db（生产尚未创建）"
        continue
    fi
    # 单次 ssh 内完成 backup + xz 压缩输出，trap 兜底清理服务器临时副本。
    (
        umask 077
        ssh -n "$host" "set -euo pipefail; trap 'sudo -n rm -f \"$remote\"' EXIT; \
            sudo -n -u fund-analysis python3 /opt/fund-analysis/current/deploy/backup.py \
                \"/var/lib/fund-analysis/$name.db\" \"$remote\" >/dev/null; \
            sudo -n xz -6 -T0 -c \"$remote\"" \
            | python3 -c 'import lzma, shutil, sys
with lzma.open(sys.stdin.buffer) as src, open(sys.argv[1], "wb") as dst:
    shutil.copyfileobj(src, dst)' "$staging/$name.db"
    )
    python3 - "$staging/$name.db" <<'PY'
import sqlite3
import sys
from contextlib import closing

# 改成 DELETE 日志模式，只读打开时不再生成 -wal / -shm。
with closing(sqlite3.connect(sys.argv[1])) as db:
    db.execute("PRAGMA journal_mode=DELETE")
    result = db.execute("PRAGMA integrity_check").fetchone()[0]
if result != "ok":
    sys.exit(f"integrity_check failed: {sys.argv[1]}: {result}")
PY
    pulled+=("$name")
done

if (( ${#pulled[@]} == 0 )); then
    echo "未拉取到任何生产数据库，保留现有快照不变" >&2
    exit 1
fi

source_release=$(ssh -n "$host" 'basename "$(readlink -f /opt/fund-analysis/current)"')
for name in "${pulled[@]}"; do
    rm -f "$target/$name.db" "$target/$name.db-wal" "$target/$name.db-shm"
    mv "$staging/$name.db" "$target/$name.db"
    chmod 400 "$target/$name.db"
done
printf 'pulled_at=%s\nsource_release=%s\ndatabases=%s\n' \
    "$(date +%Y-%m-%dT%H:%M:%S%z)" "$source_release" "${pulled[*]}" >"$target/SNAPSHOT"
chmod 600 "$target/SNAPSHOT"
echo "已更新 data/prod-snapshot/：${pulled[*]}（生产版本 $source_release）"
