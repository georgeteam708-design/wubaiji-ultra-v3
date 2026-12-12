"""Small OS adapter for resource budgets of local, short-lived child processes.

No runtime, model or media policy belongs to these Win32 bindings.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path


def is_fixed_disk(path: Path) -> bool:
    if sys.platform != "win32":
        return path.is_absolute()
    drive_type = ctypes.windll.kernel32.GetDriveTypeW
    drive_type.argtypes = [wintypes.LPCWSTR]
    drive_type.restype = wintypes.UINT
    return bool(path.anchor) and drive_type(path.anchor) == 3


def available_memory_bytes() -> int:
    """Reserve against both available physical memory and the system commit limit."""
    if sys.platform != "win32":
        return 0
    # MEMORYSTATUSEX consists of two DWORDs followed by seven DWORDLONGs.
    status = (ctypes.c_uint64 * 8)()
    status[0] = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0
    return min(status[2], status[4])


def limit_child_working_set(pid: int, maximum_bytes: int) -> None:
    """Limit the resident working set of a freshly spawned child, in bytes."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.SetProcessWorkingSetSizeEx.argtypes = [wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
    kernel.SetProcessWorkingSetSizeEx.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x0100 | 0x0400, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.SetProcessWorkingSetSizeEx(handle, 204800, maximum_bytes, 4):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.CloseHandle(handle)
