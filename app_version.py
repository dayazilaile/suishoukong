"""Application version shared by the desktop window and LAN identity."""
from pathlib import Path

VERSION = Path(__file__).with_name('VERSION').read_text(encoding='utf-8').strip()
