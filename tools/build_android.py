"""Build the Android client with Google's SDK tools and Eclipse's Java compiler.

Requires a Java 17+ runtime and keytool. SDK downloads retain repository checksum checks.
"""
import hashlib
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import urlopen
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / '.build-tools'
BUILD = ROOT / 'build' / 'android'
BASE = 'https://dl.google.com/android/repository/'


def download(url, target, expected, algorithm):
    if target.exists() and hashlib.new(algorithm, target.read_bytes()).hexdigest() == expected:
        return
    with urlopen(url, timeout=90) as response:
        body = response.read()
    if hashlib.new(algorithm, body).hexdigest() != expected:
        raise RuntimeError(f'Checksum mismatch for {target.name}')
    target.write_bytes(body)


def unpack(archive, destination):
    with zipfile.ZipFile(archive) as source:
        for item in source.infolist():
            path = (destination / item.filename).resolve()
            if not path.is_relative_to(destination.resolve()):
                raise RuntimeError('Archive contains an unsafe path')
            source.extract(item, destination)
            mode = item.external_attr >> 16
            if mode:
                path.chmod(mode & 0o777)


def run(*args):
    subprocess.run([str(arg) for arg in args], check=True, cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description='Build and sign the Suishoukong Android client')
    parser.add_argument('--keystore', type=Path, help='Use an existing signing keystore')
    parser.add_argument('--new-development-key', action='store_true', help='Explicitly allow a new development signing identity')
    args = parser.parse_args()
    key = args.keystore or CACHE / 'development.p12'
    if not key.is_file() and not args.new_development_key:
        parser.error('Signing key missing. Restore the original keystore, or explicitly use --new-development-key. A new key cannot update an APK signed with the previous key.')
    version = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
    major, minor, patch = map(int, version.split('.'))
    version_code = major * 1000000 + minor * 1000 + patch
    CACHE.mkdir(exist_ok=True)
    BUILD.mkdir(parents=True, exist_ok=True)
    with urlopen(BASE + 'repository2-1.xml', timeout=30) as response:
        metadata = ET.fromstring(response.read())
    packages = {'platform-35_r02.zip', 'build-tools_r35_linux.zip'}
    if sys.platform != 'linux':
        raise RuntimeError('This build helper currently runs on Linux with Java 17+.')
    for package in metadata.findall('remotePackage'):
        for archive in package.findall('./archives/archive'):
            name = archive.findtext('./complete/url')
            if name in packages:
                checksum = archive.findtext('./complete/checksum')
                target = CACHE / name
                download(BASE + name, target, checksum, 'sha1')
                unpack(target, CACHE)
                packages.remove(name)
    if packages:
        raise RuntimeError(f'SDK packages missing from official metadata: {packages}')
    compiler_url = 'https://repo.maven.apache.org/maven2/org/eclipse/jdt/ecj/3.37.0/ecj-3.37.0.jar'
    with urlopen(compiler_url + '.sha1', timeout=30) as response:
        compiler_hash = response.read().decode().strip()
    compiler = CACHE / 'ecj.jar'
    download(compiler_url, compiler, compiler_hash, 'sha1')
    qr_library = CACHE / 'zxing-core-3.5.3.jar'
    download('https://repo.maven.apache.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar', qr_library,
             '8d8064c1636fdaef7189dd9055c7d59950a8940a12f2293956446ec3c109fd82', 'sha256')
    android_jar = next(CACHE.glob('android-35*/android.jar'))
    aapt2 = next(CACHE.glob('android-*/aapt2'))
    build_tools = aapt2.parent
    classes = BUILD / 'classes'
    if classes.exists():
        shutil.rmtree(classes)
    classes.mkdir(exist_ok=True)
    sources = list((ROOT / 'android' / 'src').rglob('*.java'))
    run('java', '-jar', compiler, '-source', '1.8', '-target', '1.8', '-proc:none', '-encoding', 'UTF-8',
        '-bootclasspath', str(android_jar) + os.pathsep + str(build_tools / 'core-lambda-stubs.jar'),
        '-classpath', qr_library, '-d', classes, *sources)
    dex = BUILD / 'dex'
    dex.mkdir(exist_ok=True)
    run('java', '-cp', build_tools / 'lib' / 'd8.jar', 'com.android.tools.r8.D8',
        '--min-api', '23', '--lib', android_jar, '--output', dex, qr_library, *classes.rglob('*.class'))
    unsigned = BUILD / 'unsigned.apk'
    run(aapt2, 'link', '-I', android_jar, '--manifest', ROOT / 'android' / 'AndroidManifest.xml',
        '--min-sdk-version', '23', '--target-sdk-version', '35', '--version-code', str(version_code),
        '--version-name', version, '-o', unsigned)
    with zipfile.ZipFile(unsigned, 'a') as archive:
        archive.write(dex / 'classes.dex', 'classes.dex')
        archive.write(ROOT / 'android' / 'licenses' / 'zxing-LICENSE.txt', 'assets/licenses/zxing-LICENSE.txt')
    aligned = BUILD / 'aligned.apk'
    run(build_tools / 'zipalign', '-f', '4', unsigned, aligned)
    if not key.exists():
        key.parent.mkdir(parents=True, exist_ok=True)
        print('Creating a NEW development signing identity. Previous installations may require uninstalling before installing this APK.', flush=True)
        run('keytool', '-genkeypair', '-keystore', key, '-storepass', 'android', '-keypass', 'android',
            '-alias', 'development', '-keyalg', 'RSA', '-keysize', '2048', '-validity', '3650',
            '-dname', 'CN=Suishoukong Development')
    apk = ROOT / 'build' / f'Suishoukong-Android-v{version}.apk'
    run('java', '-jar', build_tools / 'lib' / 'apksigner.jar', 'sign', '--ks', key,
        '--ks-pass', 'pass:android', '--out', apk, aligned)
    run('java', '-jar', build_tools / 'lib' / 'apksigner.jar', 'verify', '--verbose', apk)
    print(f'Built and signature-verified: {apk}')


if __name__ == '__main__':
    main()
