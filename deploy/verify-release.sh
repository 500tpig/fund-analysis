#!/bin/bash
# 在服务器上执行：发布后只读核对版本、服务、接口与数据库，逐项输出 OK / FAIL / INFO。
# 用法：verify-release.sh <release-id>；有任一 FAIL 时退出码为 1。
set -uo pipefail
release_id=${1:?release ID required}
base=/opt/fund-analysis
data=/var/lib/fund-analysis
failures=0
ok() { echo "OK   $*"; }
fail() { echo "FAIL $*"; failures=$((failures + 1)); }

current=$(basename "$(readlink -f "$base/current")")
if [[ $current == "$release_id" ]]; then ok "current = $current"; else fail "current = $current（期望 $release_id）"; fi
echo "INFO previous = $(basename "$(readlink -f "$base/previous")")"

units=(fund-analysis.service fund-analysis-collect.timer)
if [[ $(systemctl show fund-analysis-simulation.timer -p UnitFileState --value) == enabled ]]; then
    units+=(fund-analysis-simulation.timer)
fi
for unit in "${units[@]}"; do
    state=$(systemctl is-active "$unit")
    if [[ $state == active ]]; then ok "$unit"; else fail "$unit = $state"; fi
done

# 只调用本机只读接口，不触发采集或写入；/valuation 检查 SPA 回退。
paths=(
    /api/funds /api/personal-operations /api/simulation/accounts
    /api/portfolio-analysis/profile /api/portfolio-analysis/decision/rules
    /api/portfolio-analysis/decision/reports /api/portfolio-analysis/daily-brief/reports
    /valuation
)
for path in "${paths[@]}"; do
    status=$(curl --silent --output /dev/null --write-out '%{http_code}' \
        --connect-timeout 2 --max-time 20 "http://127.0.0.1:8765$path")
    if [[ $status == 200 ]]; then ok "GET $path"; else fail "GET $path = $status"; fi
done

sudo -n -u fund-analysis python3 - "$data" "$release_id" <<'PY' || failures=$((failures + 1))
import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

data, release_id = Path(sys.argv[1]), sys.argv[2]
failed = False


def connect(path: Path) -> sqlite3.Connection:
    return closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True))


def holdings_state(path: Path) -> tuple[int, int, str]:
    with connect(path) as db:
        rows = db.execute("SELECT * FROM holdings ORDER BY id").fetchall()
        operations = db.execute("SELECT COUNT(*) FROM personal_operations").fetchone()[0]
    digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False, default=str).encode()).hexdigest()
    return len(rows), operations, digest[:12]


for name in ("fund_analysis.db", "portfolio_analysis.db", "fund_dossiers.db", "simulation.db"):
    path = data / name
    if not path.exists():
        print(f"INFO {name} 尚未创建")
        continue
    with connect(path) as db:
        result = db.execute("PRAGMA integrity_check").fetchone()[0]
    print(f"{'OK  ' if result == 'ok' else 'FAIL'} integrity {name} = {result}")
    failed |= result != "ok"

backup = data / "backups" / f"pre-{release_id}.db"
if backup.exists():
    before, after = holdings_state(backup), holdings_state(data / "fund_analysis.db")
    for label, index in (("持仓行数", 0), ("操作日记行数", 1)):
        same = before[index] == after[index]
        print(f"{'OK  ' if same else 'FAIL'} {label} {before[index]} -> {after[index]}")
        failed |= not same
    # 晚间净值更新会合法改写持仓金额，指纹变化只提示不判失败。
    note = "未变" if before[2] == after[2] else "已变（若发布后跑过净值采集属正常）"
    print(f"INFO 持仓指纹 {before[2]} -> {after[2]} {note}")
else:
    print(f"FAIL 找不到发布前备份 {backup}")
    failed = True
sys.exit(1 if failed else 0)
PY

if (( failures )); then
    echo "核对未通过：$failures 组失败"
    exit 1
fi
echo "核对通过"
