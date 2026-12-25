"""Tie worker processes to the life of the coordinator on Windows.

If the coordinator is killed abruptly (Task Manager, a closed terminal), it
cannot run its normal cleanup. A Windows "job object" solves this: workers
placed in the job are ended by Windows itself when the coordinator goes away.

Processes that the user's own code starts are deliberately allowed to leave
the job ("breakaway"), because Omnic only manages its own workers.

Everything here is best effort. If any step fails, the worker simply runs
without this safety net and normal cleanup still applies.
"""

from __future__ import annotations

import sys

_job_handle = None


def protect(process_handle: int) -> bool:
    """Put a process into the kill-on-close job. Returns True on success."""
    if sys.platform != "win32":
        return False
    try:
        return _protect(process_handle)
    except Exception:  # never let a safety net break a run
        return False


def _protect(process_handle: int) -> bool:
    import ctypes
    from ctypes import wintypes

    global _job_handle
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class BasicLimits(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kill_on_job_close = 0x2000
    silent_breakaway_ok = 0x1000
    extended_limit_information = 9

    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    if _job_handle is None:
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            return False
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = kill_on_job_close | silent_breakaway_ok
        if not kernel32.SetInformationJobObject(
            handle, extended_limit_information, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            return False
        # Kept open on purpose until the coordinator exits; closing it is what
        # tells Windows to end the workers.
        _job_handle = handle
    return bool(kernel32.AssignProcessToJobObject(_job_handle, int(process_handle)))
