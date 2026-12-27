from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CREATE_SUSPENDED = 0x00000004
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400

JobObjectInfoExtendedLimitInformation = 9


def _windows() -> bool:
    return sys.platform == 'win32'


@dataclass
class WindowsJobObject:
    handle: int | None = None
    enforced: dict[str, Any] = field(default_factory=dict)

    def close(self) -> None:
        if self.handle and _windows():
            import ctypes
            import ctypes.wintypes
            ctypes.windll.kernel32.CloseHandle(ctypes.wintypes.HANDLE(self.handle))
        self.handle = None


class WindowsSandboxBackend:
    name = 'windows_job_object'

    def is_available(self) -> bool:
        return _windows()

    def prepare_workspace(self, root: Path, sandbox_id: str) -> Path:
        ws = root / 'sandboxes' / sandbox_id / 'workspace'
        ws.mkdir(parents=True, exist_ok=True)
        (root / 'sandboxes' / sandbox_id / 'tmp').mkdir(parents=True, exist_ok=True)
        return ws

    def build_env(self, workspace: Path, tmp_dir: Path) -> dict[str, str]:
        # Allowlisted minimal env. Do NOT inherit parent env (prevents API key leakage).
        sys_root = os.environ.get('SystemRoot', r'C:\Windows')
        return {
            'PATH': os.environ.get('PATH', ''),
            'SystemRoot': sys_root,
            'SYSTEMROOT': sys_root,
            'WINDIR': os.environ.get('WINDIR', sys_root),
            'COMSPEC': os.environ.get('ComSpec', str(Path(sys_root) / 'System32' / 'cmd.exe')),
            'TEMP': str(tmp_dir),
            'TMP': str(tmp_dir),
            'PYTHONIOENCODING': 'utf-8',
            'PYTHONUTF8': '1',
            'PYTHONDONTWRITEBYTECODE': '1',
            'AEH_SANDBOXED': '1',
        }

    def launch_worker(
        self,
        *,
        cmd: list[str],
        workspace: Path,
        tmp_dir: Path,
        memory_limit_bytes: int | None,
        max_processes: int,
        timeout_seconds: float,
    ) -> tuple[subprocess.Popen[bytes], WindowsJobObject, dict[str, Any]]:
        if not _windows():
            raise RuntimeError('WindowsSandboxBackend is only available on Windows')
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [('ReadOperationCount', ctypes.c_ulonglong),
                        ('WriteOperationCount', ctypes.c_ulonglong),
                        ('OtherOperationCount', ctypes.c_ulonglong),
                        ('ReadTransferCount', ctypes.c_ulonglong),
                        ('WriteTransferCount', ctypes.c_ulonglong),
                        ('OtherTransferCount', ctypes.c_ulonglong)]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', wintypes.LARGE_INTEGER),
                        ('PerJobUserTimeLimit', wintypes.LARGE_INTEGER),
                        ('LimitFlags', wintypes.DWORD),
                        ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t),
                        ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.POINTER(ctypes.c_ulong)),
                        ('PriorityClass', wintypes.DWORD),
                        ('SchedulingClass', wintypes.DWORD)]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', JOBOBJECT_BASIC_LIMIT_INFORMATION),
                        ('IoInfo', IO_COUNTERS),
                        ('ProcessMemoryLimit', ctypes.c_size_t),
                        ('JobMemoryLimit', ctypes.c_size_t),
                        ('PeakProcessMemoryUsed', ctypes.c_size_t),
                        ('PeakJobMemoryUsed', ctypes.c_size_t)]

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError('CreateJobObjectW failed')

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        flags = (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
                 JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION |
                 JOB_OBJECT_LIMIT_ACTIVE_PROCESS)
        info.BasicLimitInformation.ActiveProcessLimit = max(1, int(max_processes))
        if memory_limit_bytes and memory_limit_bytes > 0:
            flags |= JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_PROCESS_MEMORY
            info.ProcessMemoryLimit = int(memory_limit_bytes)
            info.JobMemoryLimit = int(memory_limit_bytes)
        info.BasicLimitInformation.LimitFlags = flags

        res = kernel32.SetInformationJobObject(job, JobObjectInfoExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))
        if not res:
            err = ctypes.get_last_error()
            kernel32.CloseHandle(job)
            raise OSError(f'SetInformationJobObject failed: {err}')

        enforced: dict[str, Any] = {
            'backend': self.name,
            'env_sanitized': True,
            'no_host_env_inherit': True,
            'no_provider_credentials': True,
            'workspace_cwd': str(workspace),
            'job_object': True,
            'kill_on_close': True,
            'active_process_limit': int(max_processes),
            'memory_limit_bytes': int(memory_limit_bytes) if memory_limit_bytes else None,
            'timeout_seconds': float(timeout_seconds),
            'no_handle_inheritance': True,
            'breakaway_allowed': False,
            'network_isolation': False,   # NOT enforced in this slice
            'host_filesystem_isolation': False,  # NOT enforced in this slice
        }

        env = self.build_env(workspace, tmp_dir)
        # CREATE_SUSPENDED would be ideal but subprocess.Popen does not expose the thread handle.
        # We assign the job immediately after creation (small race window) and enforce limits.
        creationflags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(workspace),
            env=env,
            creationflags=creationflags,
        )
        try:
            assign_ok = kernel32.AssignProcessToJobObject(job, int(proc._handle))
            if not assign_ok:
                err = ctypes.get_last_error()
                proc.kill()
                proc.wait(timeout=5)
                kernel32.CloseHandle(job)
                raise OSError(f'AssignProcessToJobObject failed: {err}')
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            import contextlib

            with contextlib.suppress(OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                proc.kill()
            raise

        return proc, WindowsJobObject(handle=int(job), enforced=enforced), enforced

    def terminate(self, proc: subprocess.Popen[bytes] | None, job: WindowsJobObject | None) -> None:
        if job and job.handle and _windows():
            import contextlib
            import ctypes
            from ctypes import wintypes

            with contextlib.suppress(OSError, RuntimeError, ValueError, AttributeError):
                ctypes.windll.kernel32.TerminateJobObject(wintypes.HANDLE(job.handle), 1)
        if proc is not None:
            import contextlib

            with contextlib.suppress(OSError, RuntimeError, ValueError):
                proc.kill()
            with contextlib.suppress(OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
                proc.wait(timeout=5)
        if job:
            job.close()
