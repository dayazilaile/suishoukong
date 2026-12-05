from pathlib import Path
import tempfile
import unittest

from shared_files import SharedFiles


class SharedFilesTests(unittest.TestCase):
    def test_listing_pagination_and_opening(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'slides').mkdir()
            target = root / 'slides' / '汇报.pptx'
            target.write_bytes(b'fixture')
            opened = []
            files = SharedFiles(root, opened.append)
            self.assertEqual(files.list()['path'], '')
            self.assertEqual(files.list()['entries'][0]['name'], 'slides')
            self.assertEqual(files.list('slides')['entries'][0]['path'], 'slides/汇报.pptx')
            files.open('slides/汇报.pptx')
            self.assertEqual(opened, [str(target.resolve())])
            for index in range(105):
                (root / f'{index:03}.txt').write_text('fixture')
            self.assertEqual(len(files.list()['entries']), 100)
            page = files.list(offset=100)
            self.assertEqual(len(page['entries']), 6)
            self.assertEqual(page['offset'], 100)
            self.assertEqual(files.list(offset=10000)['offset'], 100)

    def test_scope_and_disabled_sharing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'shared'
            root.mkdir()
            (Path(directory) / 'outside.txt').write_text('private fixture')
            opened = []
            files = SharedFiles(root, opened.append)
            for path in ['../outside.txt', '/outside.txt', 'C:/outside.txt', '..\\outside.txt', 'file.txt:stream']:
                with self.assertRaises((ValueError, OSError)):
                    files.open(path)
            with self.assertRaises(ValueError):
                files.open('')
            self.assertEqual(opened, [])
            self.assertFalse(SharedFiles().list()['configured'])
            with self.assertRaises(ValueError):
                SharedFiles().open('file.txt')

    def test_symlink_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'shared'
            root.mkdir()
            outside = Path(directory) / 'outside.txt'
            outside.write_text('private fixture')
            try:
                (root / 'link.txt').symlink_to(outside)
            except OSError:
                self.skipTest('Symlink creation unavailable')
            files = SharedFiles(root, lambda _: self.fail('link opened'))
            self.assertEqual(files.list()['entries'], [])
            with self.assertRaises(ValueError):
                files.open('link.txt')
