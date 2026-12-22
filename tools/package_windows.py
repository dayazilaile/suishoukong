"""Create a portable Windows x64 bundle with the PSF's CPython runtime."""
import argparse
import base64
import os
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


def package_standalone():
    version = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
    if os.getenv('GITHUB_REF_TYPE') == 'tag' and os.getenv('GITHUB_REF_NAME') != 'v' + version:
        raise RuntimeError('Release tag and application version do not match')
    directory = ROOT / 'dist' / 'Suishoukong'
    if not (directory / 'Suishoukong.exe').is_file() or not (directory / '_internal').is_dir():
        raise RuntimeError('Build the Windows application first')
    archive = ROOT / 'dist' / f'Suishoukong-Windows-v{version}.zip'
    prefix = f'Suishoukong-v{version}'
    instructions = f"""随手控 v{version} · 局域网遥控器

1. 完整解压后双击 Suishoukong.exe。
2. 点击“启动随手控”，窗口显示 8 位配对码。
3. 手机安装随手控安卓客户端，搜索并选择电脑，输入配对码。
4. 即可切换或关闭窗口、选择演示文稿并预览相邻页、翻页和控制音乐。
5. 在电脑端选择共享文件夹后，控制端可浏览并打开其中的文件。
6. 电脑“连接设置与诊断”可查看网卡地址、启用实验性蓝牙直连，或设置可选的 HTTPS 证书。
7. 蓝牙控制需双方有蓝牙硬件、先完成系统配对，再在安卓客户端选择“蓝牙直连”。
8. 手机可扫码或粘贴电脑连接码；控制台支持触控板、文字输入、窗口搜索及最小化/恢复。
9. 已配对设备的键鼠权限可在电脑“连接设置与诊断”中关闭。

端口默认 8765，关闭或最小化窗口会收起到系统托盘，右键托盘图标可打开或退出。
包内已包含运行环境，请保留 _internal 文件夹。
Windows 防火墙提示时允许专用网络通信。
需要两端所在的网络允许设备互访。
可路由的不同网段可手动填写 IP 或域名；网络完全隔离时无法单靠扫描直连。
HTTPS 证书需受手机信任并覆盖访问地址。本软件不提供中继或自动开放公网端口。
"""
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output:
        for path in directory.rglob('*'):
            if path.is_file():
                output.write(path, prefix + '/' + path.relative_to(directory).as_posix())
        output.writestr(prefix + '/VERSION', version + '\n')
        output.writestr(prefix + '/使用说明.txt', instructions.encode('utf-8-sig'))
    with zipfile.ZipFile(archive) as output:
        assert output.testzip() is None
    print(archive)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--standalone', action='store_true')
    args = parser.parse_args()
    if args.standalone:
        package_standalone()
        return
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
                    '--abi', 'cp312', '--abi', 'abi3', '--only-binary=:all:', '-r', str(ROOT / 'requirements.txt'), 'pystray==0.19.5', 'pywin32==311'], check=True)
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
    for name in ['server.py', 'controller.py', 'network.py', 'app_version.py', 'VERSION', 'README.md', 'requirements.txt',
                 'start-windows.bat', 'control-windows.bat', 'presentations.py', 'shared_files.py',
                 'connections.py', 'bluetooth_link.py']:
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
