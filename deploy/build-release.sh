#!/usr/bin/env bash
# Build from a reviewed source directory and keep that frontend source in the release.
set -euo pipefail

if [[ $# -ne 3 || ! "$2" =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]]; then
    echo "Usage: $0 <source-dir> <release-id> <output-dir>" >&2
    exit 2
fi

source_dir=$(cd "$1" && pwd -P)
archive_name="fund-analysis-$2.tar.gz"
mkdir -p "$3"
output_dir=$(cd "$3" && pwd -P)
archive="$output_dir/$archive_name"
if [[ -e "$archive" ]]; then
    echo "Release archive already exists: $archive" >&2
    exit 1
fi

build_dir=$(mktemp -d "$output_dir/.release-build.XXXXXX")
trap 'rm -rf -- "$build_dir"' EXIT
staging="$build_dir/source"
mkdir "$staging"

source_paths=(
    src tests deploy pyproject.toml README.md AGENTS.md
    docs/evidence/qdii-estimate-attribution-20261028.json
    frontend/src frontend/public frontend/scripts frontend/package.json frontend/pnpm-lock.yaml
    frontend/index.html frontend/env.d.ts frontend/eslint.config.js frontend/vite.config.ts
    frontend/tsconfig.json frontend/tsconfig.app.json frontend/tsconfig.node.json
)
# release.sh 写入的版本与提交记录；手工打包时可以没有。
if [[ -f "$source_dir/RELEASE" ]]; then
    source_paths+=(RELEASE)
fi
COPYFILE_DISABLE=1 tar --no-xattrs -C "$source_dir" \
    --exclude=__pycache__ --exclude='*.pyc' --exclude='*.egg-info' --exclude=.DS_Store \
    --exclude=.env --exclude='.env.*' --exclude=.venv --exclude=node_modules \
    --exclude='*.db' --exclude='*.db-*' --exclude='*.sqlite*' --exclude='.release-build.*' \
    -cf - "${source_paths[@]}" | tar -xf - -C "$staging"

pnpm --dir "$staging/frontend" install --frozen-lockfile --prefer-offline
pnpm --dir "$staging/frontend" build
test -f "$staging/frontend/dist/index.html"

COPYFILE_DISABLE=1 tar --no-xattrs -czf "$build_dir/$archive_name" -C "$staging" \
    "${source_paths[@]}" frontend/dist
# Publish the completed archive atomically and refuse to overwrite the same release ID.
ln "$build_dir/$archive_name" "$archive"
shasum -a 256 "$archive"
