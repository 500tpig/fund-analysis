import tempfile
import unittest
from pathlib import Path

from deploy.prune_release import DATABASES, prune


class ReleaseRetentionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.releases = self.base / "releases"
        self.backups = self.base / "backups"
        self.backups.mkdir()
        for name in ("new", "prior", "old"):
            path = self.releases / name
            (path / "src/fund_analysis").mkdir(parents=True)
            (path / "pyproject.toml").touch()
            for db, suffix in DATABASES.items():
                (self.base / db).touch()
                (self.backups / f"pre-{name}{suffix}.db").write_bytes(b"db")
        (self.base / "current").symlink_to(self.releases / "new")
        (self.base / "previous").symlink_to(self.releases / "prior")

    def test_retains_live_links_one_group_and_unrelated_files(self):
        (self.releases / "other").mkdir()
        (self.releases / "link").symlink_to(self.releases / "new")
        (self.backups / "manual.db").touch()
        (self.backups / "pre-old.db-wal").touch()
        self.assertEqual(prune("backups", "new", "prior", self.base, self.base), 9)
        self.assertEqual(prune("releases", "new", "prior", self.base, self.base), 1)
        self.assertEqual({p.name for p in self.releases.iterdir()}, {"new", "prior", "link", "other"})
        self.assertEqual({p.name for p in self.backups.iterdir()},
                         {"manual.db"} | {f"pre-new{s}.db" for s in DATABASES.values()})

    def test_incomplete_backup_or_changed_links_block_cleanup(self):
        (self.backups / "pre-new-simulation.db").unlink()
        with self.assertRaises(ValueError):
            prune("backups", "new", "prior", self.base, self.base)
        with self.assertRaises(ValueError):
            prune("releases", "new", "old", self.base, self.base)
        self.assertTrue((self.releases / "prior").is_dir())
        self.assertTrue((self.backups / "pre-old.db").is_file())
