"""Kernel locks on a shared private volume; process exit releases ownership.

The lock file is deliberately never unlinked: replacing its inode would allow
another process to acquire a different lock while an existing owner is running.
"""
import os
from pathlib import Path


class Busy(RuntimeError):
    pass


class FileLock:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        self.handle = os.fdopen(fd, 'r+b')
        try:
            if self.path.stat().st_size == 0:
                self.handle.write(b'0')
                self.handle.flush()
            self.handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.handle.close()
            raise Busy('数据更新正在由另一进程执行') from exc

    def close(self):
        if not self.handle.closed:
            
            self.handle.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
