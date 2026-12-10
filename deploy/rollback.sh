#!/bin/bash
# 在服务器上执行：把代码切回 previous，并互换 current / previous（再执行一次即切回）。
# 只回滚代码，不恢复数据库；只适用于数据库结构兼容的版本，需要恢复数据库时按 README「备份与回滚」处理。
set -euo pipefail
if [[ ${1:-} != --yes ]]; then
    echo "用法：rollback.sh --yes（只切换代码版本，不恢复数据库）" >&2
    exit 2
fi
base=/opt/fund-analysis
current=$(readlink -f "$base/current")
target=$(readlink -f "$base/previous")
if [[ $target == "$current" ]]; then
    echo "previous 与 current 相同，无可回滚版本" >&2
    exit 1
fi
test -x "$target/.venv/bin/fund-analysis"
sim_state=$(systemctl show fund-analysis-simulation.timer -p UnitFileState --value)
for unit in fund-analysis-collect.timer fund-analysis-collect.service fund-analysis-simulation.timer \
    fund-analysis-simulation.service fund-analysis.service; do
    if [[ $(systemctl show "$unit" -p LoadState --value) != not-found ]]; then
        sudo -n systemctl stop "$unit"
    fi
done
ln -s "$target" "$base/current.rollback"
mv -Tf "$base/current.rollback" "$base/current"
ln -sfn "$current" "$base/previous"
sudo -n install -m 644 "$target"/deploy/systemd/* /etc/systemd/system/
sudo -n systemctl daemon-reload
sudo -n systemctl start fund-analysis.service
for attempt in {1..30}; do
    if curl --fail --silent --connect-timeout 2 --max-time 5 http://127.0.0.1:8765/api/funds >/dev/null; then
        sudo -n systemctl start fund-analysis-collect.timer
        if [[ $sim_state == enabled ]]; then
            sudo -n systemctl start fund-analysis-simulation.timer
        fi
        echo "Rolled back: $(basename "$current") -> $(basename "$target")"
        exit 0
    fi
    sleep 1
done
echo 'Startup check failed after rollback. Timers remain stopped; see journal.' >&2
exit 1
