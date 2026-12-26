# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Process-instance identity and observed exit for the compatibility controls.

A PID is reused, so the number alone never names the process that was started.
``instance_token`` reports which instance owns a number and
``observe_process_exit`` observes that instance's own exit without signalling
an identifier. The synthetic witness processes in
``tests/test_compat_qualification.py`` load this module directly instead of
the complete test module, so both sides share one definition of the token
format and the readiness bootstrap does not compile the test module.

Windows creation times, Linux procfs and macOS libproc provide the identity;
where the platform exposes no source the token is empty and no binding is
claimed.
"""
import errno
import os
import sys
import time
from pathlib import Path

PROCESS_SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def boot_token():
    """Name this boot, so a start time is never read across boots.

    A start time is counted from the boot, so the same number comes back
    after a reboot and could name another instance; the boot identifier
    keeps an earlier boot apart from a later one.
    """
    try:
        identifier = Path('/proc/sys/kernel/random/boot_id').read_text(
            encoding='utf-8', errors='replace').strip()
    except OSError:
        identifier = ''
    return identifier.split('-')[0] or 'unknown'


def _windows_creation_token(kernel, handle):
    """Read the creation time of the process object ``handle`` names."""
    import ctypes
    from ctypes import wintypes
    created, exited, kernel_time, user_time = (wintypes.FILETIME()
                                              for _ in range(4))
    if not kernel.GetProcessTimes(handle, ctypes.byref(created),
                                  ctypes.byref(exited),
                                  ctypes.byref(kernel_time),
                                  ctypes.byref(user_time)):
        raise ctypes.WinError(ctypes.get_last_error())
    return 'windows:%08x%08x' % (created.dwHighDateTime & 0xffffffff,
                                 created.dwLowDateTime & 0xffffffff)


DARWIN_PROC_PIDTBSDINFO = 3
_DARWIN_ENTRY_READER = None


def _darwin_entry_reader():
    """Load libproc and its process-table entry, once per process."""
    import ctypes
    import ctypes.util

    class ProcBsdInfo(ctypes.Structure):
        """struct proc_bsdinfo from sys/proc_info.h."""

        _fields_ = [
            ('pbi_flags', ctypes.c_uint32),
            ('pbi_status', ctypes.c_uint32),
            ('pbi_xstatus', ctypes.c_uint32),
            ('pbi_pid', ctypes.c_uint32),
            ('pbi_ppid', ctypes.c_uint32),
            ('pbi_uid', ctypes.c_uint32),
            ('pbi_gid', ctypes.c_uint32),
            ('pbi_ruid', ctypes.c_uint32),
            ('pbi_rgid', ctypes.c_uint32),
            ('pbi_svuid', ctypes.c_uint32),
            ('pbi_svgid', ctypes.c_uint32),
            ('rfu_1', ctypes.c_uint32),
            ('pbi_comm', ctypes.c_char * 16),
            ('pbi_name', ctypes.c_char * 32),
            ('pbi_nfiles', ctypes.c_uint32),
            ('pbi_pgid', ctypes.c_uint32),
            ('pbi_pjobc', ctypes.c_uint32),
            ('e_tdev', ctypes.c_uint32),
            ('e_tpgid', ctypes.c_uint32),
            ('pbi_nice', ctypes.c_int32),
            ('pbi_start_tvsec', ctypes.c_uint64),
            ('pbi_start_tvusec', ctypes.c_uint64),
        ]

    library = ctypes.CDLL(ctypes.util.find_library('proc')
                          or '/usr/lib/libproc.dylib', use_errno=True)
    library.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int,
                                     ctypes.c_uint64, ctypes.c_void_p,
                                     ctypes.c_int]
    library.proc_pidinfo.restype = ctypes.c_int
    return ctypes, ProcBsdInfo, library


def _darwin_bsd_info(pid):
    """Read libproc's process-table entry for ``pid``.

    ``None`` means no process owns the identifier at all, which is already
    its exit: a reaped child and a retired process both read that way. Any
    other refusal - no permission to inspect the process - raises instead,
    so an entry that could not be read is never taken for an exit.
    """
    global _DARWIN_ENTRY_READER
    if _DARWIN_ENTRY_READER is None:
        _DARWIN_ENTRY_READER = _darwin_entry_reader()
    ctypes, entry_type, library = _DARWIN_ENTRY_READER
    entry = entry_type()
    filled = library.proc_pidinfo(pid, DARWIN_PROC_PIDTBSDINFO, 0,
                                  ctypes.byref(entry), ctypes.sizeof(entry))
    if filled == ctypes.sizeof(entry):
        return entry
    error = ctypes.get_errno()
    if error == errno.ESRCH:
        return None
    raise OSError(error, os.strerror(error))


def instance_token(pid):
    """Report which process instance owns ``pid``, or ``None`` if none does.

    An identifier is reused, so the number alone never names the process
    that was started. The token below changes as soon as the identifier is
    handed to another process: Linux pairs this boot with the start time of
    the entry, Windows uses the creation time, macOS reads the start time
    through libproc. ``None`` means no process holds the number at all,
    which is already its exit. Where the platform exposes no such source
    the token is empty, and the caller is then told to claim no binding
    rather than guess one.
    """
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                      wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            # 87: no process object for this identifier, so nothing owns it.
            return None if ctypes.get_last_error() == 87 else ''
        try:
            return _windows_creation_token(kernel, handle)
        finally:
            kernel.CloseHandle(handle)
    if sys.platform == 'darwin':
        # macOS reports the start time as an absolute wall-clock reading
        # through libproc, so it needs no boot token: another instance
        # inherits neither that start time nor this boot. A process we may
        # not inspect reports no token, so no binding is claimed.
        try:
            entry = _darwin_bsd_info(pid)
        except OSError:
            return ''
        if entry is None:
            return None
        return 'darwin:%s:%s' % (entry.pbi_start_tvsec, entry.pbi_start_tvusec)
    if not Path('/proc/self').is_dir():
        return ''
    entry = Path('/proc') / str(pid) / 'stat'
    try:
        fields = entry.read_text(encoding='utf-8', errors='replace').rsplit(
            ')', 1)[1].split()
    except FileNotFoundError:
        return None
    # The fields after the command name start at field 3, so the start time
    # (field 22) is index 19; a short entry is never read as a token.
    if len(fields) < 20:
        return ''
    return 'linux:%s:%s' % (boot_token(), fields[19])


def linux_process_fields(pid):
    """Read the field list of a Linux process entry.

    ENOENT (the entry was reaped) and ESRCH (the pid resolved and the task
    then disappeared before its stat was generated) both mean the process
    object is gone, so they are reported as no fields. Every other read
    failure is an unknown answer and so is a malformed or truncated entry:
    those raise instead of answering, so no caller can read an unreadable
    entry as a termination it cannot prove.
    """
    entry = Path('/proc') / str(pid) / 'stat'
    try:
        text = entry.read_text(encoding='utf-8', errors='replace')
    except (FileNotFoundError, ProcessLookupError):
        return None
    parts = text.rsplit(')', 1)
    fields = parts[1].split() if len(parts) == 2 else []
    # A valid entry always carries its start time, so a shorter list proves
    # neither liveness nor termination.
    if len(fields) < 20:
        raise ValueError('unparsable /proc/%d/stat entry' % pid)
    return fields


def wait_for_linux_process_exit(pid, deadline, identity=None):
    """Report whether the Linux process entry ``pid`` names has exited."""
    while True:
        fields = linux_process_fields(pid)
        # Losing the process object is the one observed exit.
        if fields is None:
            return True
        # The entry is re-read every pass, so a token that changed proves
        # the identifier was handed to another process: the started child
        # owns the number no longer and has exited.
        if identity and (
                'linux:%s:%s' % (boot_token(), fields[19]) != identity):
            return True
        # An exited child can briefly remain an unreaped zombie: that state
        # is an exit even while its entry is listed.
        if fields[0] in ('Z', 'X'):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)


def observe_process_exit(pid, seconds, *, identity=None):
    """Report whether the started process that owns ``pid`` has exited.

    An endpoint closing is not a process exit: a peer can abort its own socket
    in its host software (Winsock WSAECONNABORTED, 10053) and keep running,
    and even a clean EOF only proves the channel closed. This reads the
    process's own state instead, and never signals an identifier.

    ``identity`` is the token the started process reported for itself (see
    ``instance_token``), so the number is never taken at face value: once
    the identifier is handed to another process, that recycled number is the
    started child's exit, never a stranger's liveness and never a
    stranger's end. Without the token only the number is left, so every
    assertion that promises a process exit passes one. An expired window is
    never an exit, and losing the process object is the one observed exit.
    An unreadable or malformed entry is neither: it refuses to answer
    rather than reporting a termination it cannot prove.
    """
    deadline = time.monotonic() + seconds
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                      wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
            ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(PROCESS_SYNCHRONIZE
                                    | PROCESS_QUERY_LIMITED_INFORMATION,
                                    False, pid)
        if not handle:
            # 87: the process object is gone, so the process has exited.
            return ctypes.get_last_error() == 87
        try:
            # The handle names one process object, so its creation time
            # cannot change while the handle is held: another token means
            # the identifier now belongs to a stranger, and the started
            # child is gone. Waiting on the handle this check just
            # cleared is then a wait on that very child.
            if identity and _windows_creation_token(kernel, handle) != identity:
                return True
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            return kernel.WaitForSingleObject(handle, remaining) == 0
        finally:
            kernel.CloseHandle(handle)
    if Path('/proc/self').is_dir():
        return wait_for_linux_process_exit(pid, deadline, identity)
    if sys.platform == 'darwin':
        while True:
            current = instance_token(pid)
            # libproc reports a reaped and a retired process as no process
            # at all, so a missing entry is the observed exit. A token
            # that changed proves the identifier was handed to another
            # process: the started child owns the number no longer.
            if current is None:
                return True
            if identity and current and current != identity:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
    while True:
        # Where this platform exposes no identity, the token is empty and
        # only the number is left to read.
        if identity:
            current = instance_token(pid)
            if current is not None and current != identity:
                return True
        try:
            # Signal 0 delivers nothing; it only proves the PID still exists.
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
