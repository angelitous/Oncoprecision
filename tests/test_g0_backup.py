from __future__ import annotations
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g0_backup
import g0_windows_storage as storage

class BackupTests(unittest.TestCase):
    def test_same_disk_destination_is_rejected_before_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            identity = storage.VolumeIdentity(
                root=str(root), volume_guid="v", drive_type=storage.DRIVE_FIXED,
                disk_numbers=(0,), bus_types=(storage.BUS_USB,), serial_present=True,
                physical_id_sha256="a" * 64, free_bytes=10**9, is_network=False,
                is_system_disk=True, is_repository_disk=True, eligible=False,
                reason="same_as_system_disk"
            )
            with patch.object(g0_backup.storage, "inspect_destination", return_value=identity):
                with self.assertRaises(g0_backup.BackupError):
                    g0_backup.create_verified_backup(root, root / "quarantine", root / "backup")

    def test_atomic_write_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "same.txt"
            g0_backup._atomic_write(target, b"stable")
            g0_backup._atomic_write(target, b"stable")
            self.assertEqual(target.read_bytes(), b"stable")

    def test_atomic_write_refuses_conflict(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "same.txt"
            target.write_bytes(b"original")
            with self.assertRaises(g0_backup.BackupError):
                g0_backup._atomic_write(target, b"replacement")
            self.assertEqual(target.read_bytes(), b"original")

    def test_symlink_in_quarantine_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source"
            source.mkdir()
            outside = root / "outside.txt"
            outside.write_text("outside")
            link = source / "linked.txt"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("Symlinks unavailable on this runner")
            with self.assertRaises(g0_backup.BackupError):
                g0_backup._copy_tree_no_symlinks(source, root / "destination")

if __name__ == "__main__":
    unittest.main(verbosity=2)
