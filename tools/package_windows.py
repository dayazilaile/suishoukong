"""Create a portable Windows x64 bundle with the PSF's CPython runtime."""
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / '.build-tools'
VERSION = '3.12.10'


def safe_extract(archive, destination):
    for name in archive.namelist():
        target = (destination / name).resolve()
        if not target.is_relative_to(destination.resolve()):
            raise RuntimeError('Unsafe archive path')
    archive.extractall(destination)


def main():
    CACHE.mkdir(exist_ok=True)
    package = CACHE / 'python-windows.nupkg'
    metadata_url = f'https://api.nuget.org/v3/registration5-semver1/python/{VERSION}.json'
    with urlopen(metadata_url, timeout=30) as response:
        metadata = json.load(response)
    with urlopen(metadata['catalogEntry'], timeout=30) as response:
        catalog = json.load(response)
    if catalog['authors'] != 'Python Software Foundation' or catalog['packageHashAlgorithm'] != 'SHA512':
        raise RuntimeError('Unexpected CPython package identity')
    if not package.exists():
        with urlopen(metadata['packageContent'], timeout=90) as response:
            package.write_bytes(response.read())
    actual = base64.b64encode(hashlib.sha512(package.read_bytes()).digest()).decode()
    if actual != catalog['packageHash']:
        raise RuntimeError('CPython package SHA512 mismatch')
    destination = ROOT / 'build' / 'windows' / 'suishoukong'
    destination.mkdir(parents=True, exist_ok=True)
    runtime = destination / 'runtime'
    runtime.mkdir(exist_ok=True)
    with zipfile.ZipFile(package) as source:
        for entry in source.infolist():
            if not entry.filename.startswith('tools/'):
                continue
            relative = entry.filename.removeprefix('tools/')
            if not relative:
                continue
            target = (runtime / relative).resolve()
            if not target.is_relative_to(runtime.resolve()):
                raise RuntimeError('Unsafe Python package path')
            if not entry.is_dir():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read(entry))
    wheels = CACHE / 'windows-wheels'
    wheels.mkdir(exist_ok=True)
    subprocess.run([sys.executable, '-m', 'pip', 'download', '--dest', str(wheels),
                    '--platform', 'win_amd64', '--python-version', '312', '--implementation', 'cp',
                    '--abi', 'cp312', '--abi', 'abi3', '--only-binary=:all:', '-r', str(ROOT / 'requirements.txt')], check=True)
    site = runtime / 'Lib' / 'site-packages'
    site.mkdir(parents=True, exist_ok=True)
    for path in wheels.glob('*.whl'):
        with zipfile.ZipFile(path) as source:
            record = next(name for name in source.namelist() if name.endswith('.dist-info/RECORD'))
            for filename, digest, _ in csv.reader(io.StringIO(source.read(record).decode())):
                if digest:
                    algorithm, expected = digest.split('=', 1)
                    actual = base64.urlsafe_b64encode(hashlib.new(algorithm, source.read(filename)).digest()).decode().rstrip('=')
                    if actual != expected:
                        raise RuntimeError(f'Wheel RECORD mismatch in {path.name}')
            safe_extract(source, site)
    for name in ['server.py', 'controller.py', 'network.py', 'README.md', 'requirements.txt',
                 'start-windows.bat', 'control-windows.bat']:
        data = (ROOT / name).read_bytes()
        if name.endswith('.bat'):
            data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        (destination / name).write_bytes(data)
    shutil.copytree(ROOT / 'web', destination / 'web', dirs_exist_ok=True)
    archive = ROOT / 'build' / 'suishoukong-windows-portable.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output:
        for path in destination.rglob('*'):
            if path.is_file():
                output.write(path, path.relative_to(destination.parent))
    with zipfile.ZipFile(archive) as output:
        assert output.testzip() is None
    print(f'Built and archive-verified: {archive}')


if __name__ == '__main__':
    main()
