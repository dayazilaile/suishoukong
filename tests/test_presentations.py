import base64
from pathlib import Path
from types import SimpleNamespace as Node
import unittest

from presentations import PresentationManager

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aB1sAAAAASUVORK5CYII=')


class Collection:
    def __init__(self, items):
        self.items = items

    @property
    def Count(self):
        return len(self.items)

    def Item(self, index):
        return self.items[index - 1]


class Slide:
    def __init__(self, index):
        self.SlideIndex = index
        self.Shapes = Node(Title=Node(TextFrame=Node(TextRange=Node(Text=f'Slide {index}'))))
        self.exports = 0

    def Export(self, path, kind, width, height):
        self.exports += 1
        Path(path).write_bytes(PNG)


class View:
    def __init__(self, document):
        self.document = document

    @property
    def Slide(self):
        return self.document.Slides.Item(self.document.current)

    def GotoSlide(self, index):
        self.document.current = index

    def Next(self):
        self.document.current = min(3, self.document.current + 1)

    def Previous(self):
        self.document.current = max(1, self.document.current - 1)

    def Exit(self):
        del self.document.SlideShowWindow


class Window:
    HWND = 123

    def __init__(self, document):
        self.View = View(document)
        self.activated = False

    def Activate(self):
        self.activated = True


class Document:
    def __init__(self, name):
        self.Name = name
        self.FullName = name
        self.current = 2
        self.Slides = Collection([Slide(index) for index in range(1, 4)])
        self.Windows = Collection([Window(self)])
        self.PageSetup = Node(SlideWidth=16, SlideHeight=9)
        self.SlideShowSettings = Node(Run=self.run)

    def run(self):
        self.SlideShowWindow = Node(View=View(self), HWND=123)


class Controller:
    def __init__(self):
        self.focused = []

    def focus_office_window(self, hwnd):
        self.focused.append(hwnd)


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.document = Document('汇报.pptx')
        self.application = Node(Presentations=Collection([self.document]))
        self.controller = Controller()
        self.manager = PresentationManager(self.controller, lambda: [('kwpp.Application', 'WPS', self.application),
                                                                      ('wpp.Application', 'WPS', self.application)])

    def tearDown(self):
        self.manager.close()

    def document_id(self):
        return self.manager.call('state')['documents'][0]['id']

    def test_tabs_selection_adjacent_pages_and_preview(self):
        state = self.manager.call('state')
        self.assertEqual(len(state['documents']), 1)
        document_id = state['documents'][0]['id']
        self.manager.call('select', document_id)
        self.assertTrue(self.document.Windows.Item(1).activated)
        state = self.manager.call('state', document_id)['selected']
        self.assertEqual(state['current'], 2)
        self.assertEqual([slide['index'] for slide in state['slides']], [1, 2, 3])
        self.assertEqual(self.manager.call('preview', document_id, 1), PNG)
        self.assertEqual(self.manager.call('preview', document_id, 1), PNG)
        self.assertEqual(self.document.Slides.Item(1).exports, 1)
        self.assertEqual(self.manager.call('action', document_id, 'page_next')['current'], 3)
        self.manager.call('action', document_id, 'page_next')
        self.assertEqual(self.document.current, 3)

    def test_slideshow_and_stale_document(self):
        document_id = self.document_id()
        self.manager.call('action', document_id, 'present_start')
        self.assertTrue(self.manager.call('state', document_id)['selected']['showing'])
        self.manager.call('action', document_id, 'page_previous')
        self.assertEqual(self.document.current, 1)
        self.manager.call('action', document_id, 'present_exit')
        self.assertFalse(self.manager.call('state', document_id)['selected']['showing'])
        with self.assertRaises(ValueError):
            self.manager.call('preview', document_id, 0)
        self.application.Presentations.items.clear()
        with self.assertRaises(ValueError):
            self.manager.call('action', document_id, 'page_next')
        self.assertIsNone(self.manager.call('state', document_id)['selected'])

    def test_stopped_service_rejects_actions(self):
        self.manager.close()
        with self.assertRaises(RuntimeError):
            self.manager.call('state')
