#!/usr/bin/env python3
"""Windows volume and physical-disk identity using native APIs only.

No PowerShell, WMI, shell, or third-party package is required. Unknown or
multi-disk identities are rejected rather than treated as independent storage.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import platform
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

class StorageError(RuntimeError):
    pass

DRIVE_UNKNOWN, DRIVE_NO_ROOT, DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_REMOTE = 0, 1, 2, 3, 4
BUS_USB, BUS_1394, BUS_SD, BUS_MMC = 7, 4, 12, 13
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x00560000
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
GENERIC_READ = 0x80000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

@dataclass(frozen=True)
class VolumeIdentity:
    root: str
    volume_guid: str
    drive_type: int
    disk_numbers: tuple[int, ...]
    bus_types: tuple[int, ...]
    serial_present: bool
    physical_id_sha256: str
    free_bytes: int
    is_network: bool
    is_system_disk: bool
    is_repository_disk: bool
    eligible: bool
    reason: str

    def public_dict(self) -> dict:
        value = asdict(self)
        value["disk_numbers"] = list(self.disk_numbers)
        value["bus_types"] = list(self.bus_types)
        return value

def _require_windows() -> None:
    if os.name != "nt":
        raise StorageError("La identificación de discos físicos requiere Windows.")

def _kernel32():
    _require_windows()
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetVolumePathNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
    kernel.GetVolumePathNameW.restype = ctypes.c_int
    kernel.GetVolumeNameForVolumeMountPointW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong]
    kernel.GetVolumeNameForVolumeMountPointW.restype = ctypes.c_int
    kernel.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    kernel.GetDriveTypeW.restype = ctypes.c_uint
    kernel.CreateFileW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
        ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p,
    ]
    kernel.CreateFileW.restype = ctypes.c_void_p
    kernel.DeviceIoControl.argtypes = [
        ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
        ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p,
    ]
    kernel.DeviceIoControl.restype = ctypes.c_int
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = ctypes.c_int
    kernel.GetDiskFreeSpaceExW.argtypes = [
        ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulonglong),
        ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(ctypes.c_ulonglong),
    ]
    kernel.GetDiskFreeSpaceExW.restype = ctypes.c_int
    kernel.GetLogicalDrives.argtypes = []
    kernel.GetLogicalDrives.restype = ctypes.c_ulong
    return kernel

def _volume_root(path: str | Path) -> str:
    kernel = _kernel32()
    buffer = ctypes.create_unicode_buffer(32768)
    if not kernel.GetVolumePathNameW(str(Path(path).resolve()), buffer, len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())
    return buffer.value

def _volume_guid(root: str) -> str:
    buffer = ctypes.create_unicode_buffer(1024)
    if not _kernel32().GetVolumeNameForVolumeMountPointW(root, buffer, len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())
    return buffer.value

def _drive_type(root: str) -> int:
    return int(_kernel32().GetDriveTypeW(root))

def _open_device(name: str):
    handle = _kernel32().CreateFileW(
        name, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
        None, OPEN_EXISTING, 0, None
    )
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle

def _device_io(handle, code: int, out_size: int, in_buffer=None) -> bytes:
    out = ctypes.create_string_buffer(out_size)
    returned = ctypes.c_ulong()
    in_ptr = ctypes.byref(in_buffer) if in_buffer is not None else None
    in_size = ctypes.sizeof(in_buffer) if in_buffer is not None else 0
    ok = _kernel32().DeviceIoControl(
        handle, code, in_ptr, in_size, out, out_size,
        ctypes.byref(returned), None
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return out.raw[:returned.value]

def _disk_numbers(root: str) -> tuple[int, ...]:
    handle = _open_device("\\\\.\\" + root[0] + ":")
    try:
        raw = _device_io(handle, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, 4096)
    finally:
        _kernel32().CloseHandle(handle)
    if len(raw) < 4:
        raise StorageError("Respuesta incompleta al consultar extents del volumen.")
    count = struct.unpack_from("<I", raw, 0)[0]
    if count < 1 or count > 64 or len(raw) < 8 + count * 24:
        raise StorageError("Estructura de extents inválida o ambigua.")
    return tuple(sorted({struct.unpack_from("<I", raw, 8 + i * 24)[0] for i in range(count)}))

def _disk_properties(number: int) -> tuple[int, str, bool]:
    handle = _open_device(f"\\\\.\\PhysicalDrive{number}")
    try:
        class Query(ctypes.Structure):
            _fields_ = [("PropertyId", ctypes.c_ulong), ("QueryType", ctypes.c_ulong), ("AdditionalParameters", ctypes.c_ubyte * 1)]
        query = Query(0, 0)  # StorageDeviceProperty / PropertyStandardQuery
        raw = _device_io(handle, IOCTL_STORAGE_QUERY_PROPERTY, 4096, query)
    finally:
        _kernel32().CloseHandle(handle)
    if len(raw) < 36:
        raise StorageError("Descriptor físico incompleto.")
    bus = struct.unpack_from("<I", raw, 28)[0]
    vendor_off, product_off, _revision_off, serial_off = struct.unpack_from("<IIII", raw, 12)
    def field(offset: int) -> str:
        if offset <= 0 or offset >= len(raw):
            return ""
        end = raw.find(b"\0", offset)
        if end < 0:
            end = len(raw)
        return raw[offset:end].decode("utf-8", errors="replace").strip()
    vendor, product, serial = field(vendor_off), field(product_off), field(serial_off)
    present = bool(serial and any(ch.isalnum() for ch in serial))
    material = "|".join((str(bus), vendor, product, serial)).encode("utf-8")
    digest = hashlib.sha256(material).hexdigest() if present else ""
    return bus, digest, present

def _free_bytes(root: str) -> int:
    available = ctypes.c_ulonglong()
    total = ctypes.c_ulonglong()
    free = ctypes.c_ulonglong()
    if not _kernel32().GetDiskFreeSpaceExW(root, ctypes.byref(available), ctypes.byref(total), ctypes.byref(free)):
        raise ctypes.WinError(ctypes.get_last_error())
    return int(available.value)

def _physical_for_path(path: str | Path) -> tuple[str, tuple[int, ...], tuple[int, ...], bool]:
    root = _volume_root(path)
    disks = _disk_numbers(root)
    buses, hashes, serials = [], [], []
    for number in disks:
        bus, digest, present = _disk_properties(number)
        buses.append(bus)
        hashes.append(digest)
        serials.append(present)
    # Multi-disk volumes are intentionally not treated as independent.
    digest = hashlib.sha256("|".join(sorted(hashes)).encode()).hexdigest() if hashes and all(hashes) else ""
    return root, disks, tuple(buses), bool(serials and all(serials) and digest)

def inspect_destination(path: str | Path, repository_root: str | Path) -> VolumeIdentity:
    _require_windows()
    target = Path(path).expanduser().resolve()
    if not target.exists() or not target.is_dir():
        raise StorageError("El destino de respaldo debe existir y ser una carpeta.")
    root, disks, buses, identity_ok = _physical_for_path(target)
    system_root = _volume_root(os.environ.get("SystemRoot", r"C:\Windows"))
    repo_root = _volume_root(Path(repository_root).resolve())
    system_disks = set(_disk_numbers(system_root))
    repo_disks = set(_disk_numbers(repo_root))
    kind = _drive_type(root)
    network = kind == DRIVE_REMOTE
    free = _free_bytes(root)
    system = bool(set(disks) & system_disks)
    repo = bool(set(disks) & repo_disks)
    external_bus = bool(buses) and all(bus in {BUS_USB, BUS_1394, BUS_SD, BUS_MMC} for bus in buses)
    eligible = (
        identity_ok and len(disks) == 1 and not network and not system and not repo
        and kind in {DRIVE_REMOVABLE, DRIVE_FIXED} and external_bus
    )
    reasons = []
    if network: reasons.append("network_volume")
    if len(disks) != 1: reasons.append("multi_disk_or_unknown_extents")
    if not identity_ok: reasons.append("physical_identity_unavailable")
    if system: reasons.append("same_as_system_disk")
    if repo: reasons.append("same_as_repository_disk")
    if not external_bus: reasons.append("not_an_external_bus")
    if kind not in {DRIVE_REMOVABLE, DRIVE_FIXED}: reasons.append("unsupported_drive_type")
    return VolumeIdentity(
        root=root, volume_guid=_volume_guid(root), drive_type=kind,
        disk_numbers=disks, bus_types=buses, serial_present=identity_ok,
        physical_id_sha256=(
            hashlib.sha256("|".join(sorted(_disk_properties(n)[1] for n in disks)).encode()).hexdigest()
            if identity_ok else ""
        ),
        free_bytes=free, is_network=network, is_system_disk=system,
        is_repository_disk=repo, eligible=eligible,
        reason="eligible" if eligible else ",".join(reasons) or "ineligible"
    )

def discover_external_volumes(repository_root: str | Path, min_free_bytes: int = 1) -> list[VolumeIdentity]:
    _require_windows()
    mask = int(_kernel32().GetLogicalDrives())
    found: list[VolumeIdentity] = []
    for index in range(26):
        if not (mask & (1 << index)):
            continue
        root = f"{chr(65 + index)}:\\"
        if _drive_type(root) == DRIVE_REMOTE:
            continue
        try:
            candidate = inspect_destination(root, repository_root)
        except (OSError, StorageError):
            continue
        if candidate.eligible and candidate.free_bytes >= min_free_bytes:
            found.append(candidate)
    return sorted(found, key=lambda item: item.root)

def is_independent_external(identity: VolumeIdentity) -> bool:
    return bool(
        identity.eligible and identity.serial_present and len(identity.disk_numbers) == 1
        and not identity.is_network and not identity.is_system_disk
        and not identity.is_repository_disk and identity.physical_id_sha256
    )
