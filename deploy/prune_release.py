"""仅在发布核对通过后执行。分别以服务用户和发布用户清理各自的文件。"""

import re
import shutil
import sys
from pathlib import Path

DATABASES = {
    "fund_analysis.db": "",
    "portfolio_analysis.db": "-portfolio",
    "fund_dossiers.db": "-dossiers",
    "simulation.db": "-simulation",
}


def prune(kind: str, current: str, previous: str, base: Path, data: Path) -> int:
    releases = base / "releases"
    keep = {current, previous}
    if len(keep) != 2 or releases.is_symlink():
        raise ValueError("版本目录或回退目标异常")
    for link, name in (("current", current), ("previous", previous)):
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name)
                or (base / link).resolve(strict=True) != releases / name
                or not (releases / name / "src/fund_analysis").is_dir()):
            raise ValueError(f"{link} 与本次发布不符")
    old = [path for path in releases.iterdir() if path.name not in keep
           and not path.is_symlink() and (path / "src/fund_analysis").is_dir()
           and (path / "pyproject.toml").is_file()]

    if kind == "releases":
        for path in old:
            shutil.rmtree(path)
        return len(old)
    if kind != "backups":
        raise ValueError(kind)

    backups = data / "backups"
    if backups.is_symlink():
        raise ValueError("备份目录不能是链接")
    for db, suffix in DATABASES.items():
        target = backups / f"pre-{current}{suffix}.db"
        if db == "fund_analysis.db" or (data / db).exists():
            if target.is_symlink() or not target.is_file() or not target.stat().st_size:
                raise ValueError(f"新备份缺失或为空：{target}")
    # 上一版的程序仍可回退，但它发布前的备份已由本次备份取代。
    names = {previous, *(path.name for path in old)}
    protected = {f"pre-{current}{suffix}.db" for suffix in DATABASES.values()}
    files = set()
    for name in names:
        for suffix in DATABASES.values():
            filename = f"pre-{name}{suffix}.db"
            if filename not in protected:
                files.update(backups / (filename + tail) for tail in ("", "-wal", "-shm"))
    targets = [path for path in files if path.is_file() and not path.is_symlink()]
    for path in targets:
        path.unlink()
    return len(targets)


if __name__ == "__main__":
    kind, current, previous = sys.argv[1:]
    count = prune(kind, current, previous, Path("/opt/fund-analysis"), Path("/var/lib/fund-analysis"))
    print(f"{kind} 清理完成：{count}")
