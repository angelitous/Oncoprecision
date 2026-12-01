from __future__ import annotations
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g0_windows_storage as storage

class WindowsStorageTests(unittest.TestCase):
    def _identity(self, **changes):
        values = dict(
            root="E:\\", volume_guid="\\\\?\\Volume{x}\\", drive_type=storage.DRIVE_FIXED,
            disk_numbers=(2,), bus_types=(storage.BUS_USB,), serial_present=True,
            physical_id_sha256="a" * 64, free_bytes=10**10, is_network=False,
            is_system_disk=False, is_repository_disk=False, eligible=True, reason="eligible"
        )
        values.update(changes)
        return storage.VolumeIdentity(**values)

    def test_independent_usb_disk_is_eligible(self):
        self.assertTrue(storage.is_independent_external(self._identity()))

    def test_same_system_disk_is_rejected(self):
        self.assertFalse(storage.is_independent_external(self._identity(is_system_disk=True, eligible=False)))

    def test_network_volume_is_rejected(self):
        self.assertFalse(storage.is_independent_external(self._identity(is_network=True, eligible=False)))

    def test_multi_disk_volume_is_rejected(self):
        self.assertFalse(storage.is_independent_external(self._identity(disk_numbers=(2, 3), eligible=False)))

    def test_unknown_physical_identity_is_rejected(self):
        self.assertFalse(storage.is_independent_external(self._identity(serial_present=False, physical_id_sha256="", eligible=False)))

    def test_detection_failure_does_not_claim_hardware(self):
        from unittest.mock import patch
        with patch.object(storage, "_require_windows", side_effect=storage.StorageError("mocked backend unavailable")):
            with self.assertRaises(storage.StorageError):
                storage.discover_external_volumes(Path.cwd())

if __name__ == "__main__":
    unittest.main(verbosity=2)
