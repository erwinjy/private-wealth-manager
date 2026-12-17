"""Explicitly provisioned private secret files implementing existing SecretStore.

Never choose a writable directory implicitly. Deployment must supply a dedicated
0700 root outside Source/static/evidence. Backup encrypts this config root. File
contents are not part of the model registry, audit data or API responses.
"""
import os
from pathlib import Path
import re
import stat
from src.providers.secrets import SecretStore


class ManagedModelSecrets(SecretStore):
    def __init__(self, root):
        self.root = Path(root).absolute()
        self._check_root()

    def _check_root(self):
        if not self.root.is_dir() or any(p.is_symlink() for p in (self.root, *self.root.parents)):
            raise ValueError('Provisioned real private secret root required')
        info = self.root.stat()
        if os.name != 'nt' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
            raise ValueError('Secret root must be owner-only 0700')

    def _path(self, name):
        self._check_root()
        if not re.fullmatch(r'AI_[A-F0-9]{48}', name):
            raise ValueError('Managed AI secret reference required')
        return self.root / name

    def get(self, name):
        if not name.startswith('AI_'):
            return super().get(name)
        path = self._path(name)
        if path.is_symlink():
            raise ValueError('Secret symlink refused')
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as f:
            info = os.fstat(f.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 4096 or
                    (os.name != 'nt' and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600))):
                raise ValueError('Private regular secret file required')
            return f.read(4097).decode('utf-8')

    def set(self, name, value):
        if not isinstance(value, str) or not 1 <= len(value.encode('utf-8')) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in value):
            raise ValueError('Bounded non-whitespace credential required')
        path = self._path(name)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(value.encode('utf-8')); f.flush(); os.fsync(f.fileno())
