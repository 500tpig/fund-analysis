#!/usr/bin/env bash
# 本机一条命令发布：检查 → 从 HEAD 打包 → 上传 → 用新包自带脚本安装 → 发布后核对 → 打 tag。
# 用法：deploy/release.sh <release-id> [--dry-run]
#   --dry-run 只做检查和打包，不连接服务器。
# 终端只输出步骤和核对结果；命令详细输出写入日志文件，失败时打印日志末尾。
set -euo pipefail

host=${FUND_ANALYSIS_DEPLOY_HOST:-ocvps}
if [[ $# -lt 1 || $# -gt 2 || ! "$1" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ || ( $# -eq 2 && $2 != --dry-run ) ]]; then
    echo "Usage: $0 <release-id> [--dry-run]" >&2
    exit 2
fi
release_id=$1
dry_run=false
[[ ${2:-} == --dry-run ]] && dry_run=true

repo=$(git rev-parse --show-toplevel)
cd "$repo"
work="${TMPDIR:-/tmp}"
work="${work%/}/fund-analysis-release"
mkdir -p "$work"
log="$work/$release_id.log"
archive_name="fund-analysis-$release_id.tar.gz"

say() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*"; printf '\n== %s\n' "$*" >>"$log"; }
die() { echo "停止：$*" >&2; echo "日志：$log" >&2; exit 1; }
run() {
    if ! "$@" >>"$log" 2>&1; then
        echo "失败：$*" >&2
        tail -n 30 "$log" >&2
        die "命令失败"
    fi
}

: >"$log"
say "检查工作区（$release_id）"
[[ -z $(git status --porcelain) ]] || die "工作区有未提交改动，先提交或暂存"
[[ $(git branch --show-current) == main ]] || die "只从 main 发布"
! git rev-parse -q --verify "refs/tags/prod/$release_id" >/dev/null || die "tag prod/$release_id 已存在"
commit=$(git rev-parse HEAD)

say "后端测试"
run env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src .venv/bin/python -m unittest discover -s tests
run .venv/bin/python -m compileall -q src
say "前端检查"
run pnpm --dir frontend check:routes
run node frontend/scripts/check-today-profit.mjs
run node frontend/scripts/check-refresh-policy.mjs
run pnpm --dir frontend typecheck
run pnpm --dir frontend lint

say "从 HEAD 打包（${commit:0:12}）"
source_dir=$(mktemp -d "$work/.source.XXXXXX")
out_dir=$work
$dry_run && out_dir=$(mktemp -d "$work/.dry-run.XXXXXX")
trap 'rm -rf -- "$source_dir"; $dry_run && rm -rf -- "$out_dir"' EXIT
git archive HEAD | tar -xf - -C "$source_dir"
printf 'release_id=%s\ncommit=%s\nbuilt_at=%s\n' \
    "$release_id" "$commit" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$source_dir/RELEASE"
run bash deploy/build-release.sh "$source_dir" "$release_id" "$out_dir"
archive="$out_dir/$archive_name"
sha=$(shasum -a 256 "$archive" | cut -d' ' -f1)
echo "     包 $archive_name  SHA-256 ${sha:0:16}…"

if $dry_run; then
    say "dry-run 完成：检查与打包通过，未连接服务器"
    exit 0
fi

say "服务器预检（$host）"
previous=$(ssh "$host" 'basename "$(readlink -f /opt/fund-analysis/current)"') || die "无法连接 $host"
ssh "$host" "test ! -e /opt/fund-analysis/releases/$release_id" || die "服务器已有版本 $release_id"
ssh "$host" 'curl --fail --silent --connect-timeout 2 --max-time 5 http://127.0.0.1:8765/api/funds >/dev/null' \
    || die "当前版本 $previous 不健康，先处理再发布"
echo "     当前版本 $previous"

say "上传并安装（短暂停机）"
run scp -q "$archive" "$host:/tmp/$archive_name"
# 解出新包里的安装脚本再执行，避免沿用旧版本脚本；无论成功失败都清理远端临时文件。
if ! ssh "$host" "set -euo pipefail; t=\$(mktemp -d); trap 'rm -rf -- \"\$t\" \"/tmp/$archive_name\"' EXIT; \
    tar -xzf \"/tmp/$archive_name\" -C \"\$t\" deploy/install-release.sh; \
    bash \"\$t/deploy/install-release.sh\" \"/tmp/$archive_name\" \"$release_id\"" >>"$log" 2>&1; then
    tail -n 30 "$log" >&2
    echo "安装失败。先确认当前版本：ssh $host 'readlink -f /opt/fund-analysis/current'；仅在已切换到 $release_id 且服务未恢复时再回滚。" >&2
    die "安装失败"
fi

say "发布后核对"
if ! ssh "$host" "bash /opt/fund-analysis/releases/$release_id/deploy/verify-release.sh $release_id" | tee -a "$log"; then
    echo "核对未通过。确认需要回滚时：ssh $host 'bash /opt/fund-analysis/current/deploy/rollback.sh --yes'" >&2
    die "发布后核对失败（新版本仍在运行）"
fi

say "保留当前版、上一版和本次发布前的一组数据库备份"
[[ "$previous" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]] || die "上一版本号无效，停止清理"
prune="/opt/fund-analysis/releases/$release_id/deploy/prune_release.py"
ssh "$host" "sudo -n -u fund-analysis python3 $prune backups $release_id $previous && python3 $prune releases $release_id $previous" \
    || die "新版本已通过核对，清理未完成，检查后再打标签"

git tag -a "prod/$release_id" -m "production release $release_id (previous: $previous, sha256: $sha)" "$commit"
rm -f -- "$archive"
say "完成：$previous -> $release_id，已打 tag prod/$release_id"
