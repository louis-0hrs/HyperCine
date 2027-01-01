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


def _linux_token(fields, boot):
    """Name the instance a /proc/<pid>/stat record describes, or ``None``.

    The fields after the command name start at field 3, so the start time
    (field 22) is index 19. A short record, a start time that is not a
    clock-tick count or an unavailable boot identity does not name an
    instance: a comparison against a reported token then proves nothing and
    must never be read as an exit.
    """
    if boot in ('', 'unknown') or len(fields) < 20:
        return None
    ticks = fields[19]
    if not (ticks.isascii() and ticks.isdigit()):
        return None
    return 'linux:%s:%s' % (boot, ticks)


_LINUX_STAT_STATES = frozenset('RSDZTtWXxKPI')
_LINUX_SIGNED_STAT_FIELDS = frozenset((5, 13, 14, 15, 16))


def _is_linux_stat_number(value, signed=False):
    """Return whether ``value`` is an integer field of a procfs stat record."""
    if value.startswith('-'):
        if not signed:
            return False
        value = value[1:]
    return value.isascii() and value.isdigit()


def _linux_stat_fields(pid, record):
    """Return the fields after the command name of a complete stat record.

    A ``/proc/<pid>/stat`` record begins with the identifier it describes,
    followed by a space, the command name in parentheses, a space, the
    state and the numeric fields through the start time. A record for
    another identifier, one without those required delimiters or a complete
    command field, one with an unknown state, a non-numeric field before
    the start time, or one too short to carry a start time does not describe
    the expected process instance: it must stay unresolved rather than
    prove anything about that instance.
    """
    prefix = '%s (' % pid
    if not record.startswith(prefix):
        return None
    opening = len(prefix) - 1
    closing = record.rfind(')')
    if closing <= opening or closing + 1 >= len(record):
        return None
    if record[closing + 1] != ' ':
        return None
    fields = record[closing + 2:].split()
    if len(fields) < 20 or fields[0] not in _LINUX_STAT_STATES:
        return None
    for index in range(1, 20):
        if not _is_linux_stat_number(
                fields[index], index in _LINUX_SIGNED_STAT_FIELDS):
            return None
    return fields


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
        record = entry.read_text(encoding='utf-8', errors='replace')
    except FileNotFoundError:
        return None
    fields = _linux_stat_fields(pid, record)
    if fields is None:
        return ''
    return _linux_token(fields, boot_token()) or ''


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
    Only an unambiguous observation made by the cutoff is an exit: a record
    that could not be read, a short or malformed one, or one whose instance
    token cannot be built is left unresolved, and an exit first observed
    after the cutoff is not an exit within it.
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
            gone = ctypes.get_last_error() == 87
            return gone and time.monotonic() <= deadline
        try:
            # The handle names one process object, so its creation time
            # cannot change while the handle is held: another token means
            # the identifier now belongs to a stranger, and the started
            # child is gone. Waiting on the handle this check just
            # cleared is then a wait on that very child.
            if identity and _windows_creation_token(kernel, handle) != identity:
                return time.monotonic() <= deadline
            remaining = max(0, int((deadline - time.monotonic()) * 1000))
            return (kernel.WaitForSingleObject(handle, remaining) == 0
                    and time.monotonic() <= deadline)
        finally:
            kernel.CloseHandle(handle)
    if Path('/proc/self').is_dir():
        entry = Path('/proc') / str(pid) / 'stat'
        boot = boot_token() if identity else ''
        while True:
            exited = False
            try:
                record = entry.read_text(encoding='utf-8', errors='replace')
            except (FileNotFoundError, ProcessLookupError):
                # No entry owns the identifier: the process is gone.
                exited = True
            except OSError:
                # Access denial or another refusal is not proof of exit.
                exited = False
            else:
                fields = _linux_stat_fields(pid, record)
                if fields is not None and fields[0] in ('Z', 'X'):
                    # An exited child can briefly remain an unreaped
                    # zombie: a complete record for the expected identifier
                    # in that state is an exit even while its entry is still
                    # listed. A truncated or malformed record stays
                    # unresolved.
                    if identity:
                        # Without a buildable instance token the record does
                        # not prove which instance it names.
                        exited = _linux_token(fields, boot) is not None
                    else:
                        exited = True
                elif fields is not None and identity:
                    # The entry is re-read every pass, so a valid token
                    # that changed proves the identifier was handed to
                    # another process: the started child owns the number
                    # no longer and has exited. A record whose token
                    # cannot be built stays unresolved.
                    token = _linux_token(fields, boot)
                    exited = token is not None and token != identity
            if exited:
                return time.monotonic() <= deadline
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
    if sys.platform == 'darwin':
        while True:
            current = instance_token(pid)
            # libproc reports a reaped and a retired process as no process
            # at all, so a missing entry is the observed exit. A token
            # that changed proves the identifier was handed to another
            # process: the started child owns the number no longer.
            if current is None:
                return time.monotonic() <= deadline
            if identity and current and current != identity:
                return time.monotonic() <= deadline
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
    while True:
        # Where this platform exposes no identity, the token is empty and
        # only the number is left to read.
        if identity:
            current = instance_token(pid)
            if current and current != identity:
                return time.monotonic() <= deadline
        try:
            # Signal 0 delivers nothing; it only proves the PID still exists.
            os.kill(pid, 0)
        except ProcessLookupError:
            return time.monotonic() <= deadline
        except OSError:
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
