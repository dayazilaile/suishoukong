"""Owner-selected folder browsing and opening, constrained to its real directory."""
import os
from pathlib import Path
import stat


class SharedFiles:
    def __init__(self, root=None, opener=None):
        self.root = Path(root).resolve(strict=True) if root else None
        if self.root is not None and not self.root.is_dir():
            raise ValueError('请选择一个存在的共享文件夹。')
        self.opener = opener or getattr(os, 'startfile', None)

    def resolve(self, relative):
        if self.root is None:
            raise ValueError('请先在被控电脑选择共享文件夹。')
        if not isinstance(relative, str) or '\x00' in relative or ':' in relative:
            raise ValueError('文件路径无效。')
        normalized = relative.replace('\\', '/')
        path = Path(normalized)
        if path.is_absolute() or '..' in path.parts:
            raise ValueError('文件路径超出共享文件夹。')
        candidate = self.root
        for part in path.parts:
            candidate = candidate / part
            info = candidate.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise ValueError('共享文件夹内的链接和重解析点无法访问。')
        actual = candidate.resolve(strict=True)
        if not actual.is_relative_to(self.root):
            raise ValueError('文件路径超出共享文件夹。')
        return actual

    def list(self, relative='', offset=0):
        if self.root is None:
            return {'configured': False, 'root': '', 'path': '', 'entries': [], 'total': 0, 'offset': 0}
        directory = self.resolve(relative)
        if not directory.is_dir():
            raise ValueError('请选择文件夹。')
        entries = []
        for path in directory.iterdir():
            try:
                info = path.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                    continue
                if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
                    continue
                entries.append({'name': path.name, 'path': path.relative_to(self.root).as_posix(),
                                'directory': path.is_dir(), 'size': info.st_size})
            except OSError:
                continue
        entries.sort(key=lambda entry: (not entry['directory'], entry['name'].casefold()))
        relative_path = directory.relative_to(self.root).as_posix()
        offset = min(offset, max(0, (len(entries) - 1) // 100 * 100))
        return {'configured': True, 'root': self.root.name, 'path': '' if relative_path == '.' else relative_path,
                'entries': entries[offset:offset + 100], 'offset': offset, 'total': len(entries)}

    def open(self, relative):
        path = self.resolve(relative)
        if not path.is_file():
            raise ValueError('请选择文件。')
        if self.opener is None:
            raise RuntimeError('文件打开功能需要 Windows 被控端。')
        self.opener(str(path))
