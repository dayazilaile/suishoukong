"""Exercise the shared Android address parser and QR decoder on a desktop JVM."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from connections import connection_link
import qrcode


def main():
    cache = ROOT / '.build-tools'
    compiler, library = cache / 'ecj.jar', cache / 'zxing-core-3.5.3.jar'
    if not compiler.is_file() or not library.is_file():
        raise SystemExit('Build Android first to prepare the verified compiler and QR library.')
    output = ROOT / 'build' / 'android-core-tests'
    output.mkdir(parents=True, exist_ok=True)
    image = output / 'connection.png'
    qrcode.make(connection_link('https://example.com:8765', 'f24a1225-9334-4cea-bb47-d10f130dc534')).save(image)
    import os
    subprocess.run(['java', '-jar', str(compiler), '-source', '1.8', '-target', '1.8', '-proc:none', '-encoding', 'UTF-8',
                    '-classpath', str(library), '-d', str(output),
                    str(ROOT / 'android/src/cn/suishoukong/remote/EndpointAddress.java'),
                    str(ROOT / 'android/tests/ConnectionParserTest.java')], check=True)
    subprocess.run(['java', '-Djava.awt.headless=true', '-cp', str(output) + os.pathsep + str(library),
                    'ConnectionParserTest', str(image)], check=True)


if __name__ == '__main__':
    main()
