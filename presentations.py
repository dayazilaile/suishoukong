"""PowerPoint/WPS automation on one STA thread, with bounded preview caching."""
from collections import OrderedDict
from concurrent.futures import CancelledError, Future, InvalidStateError, TimeoutError
import hashlib
import os
from pathlib import Path
from queue import Empty, Full, Queue
import sys
import tempfile
import threading
import time


def optional(operation, default=None):
    # Office editions expose different COM properties. Keep compatibility at this boundary.
    try:
        return operation()
    except Exception:
        return default


def running_applications():
    if sys.platform != 'win32':
        return []
    import win32com.client
    result = []
    for program, label in [('PowerPoint.Application', 'PowerPoint'), ('kwpp.Application', 'WPS'),
                           ('wpp.Application', 'WPS')]:
        application = optional(lambda: win32com.client.GetActiveObject(program))
        if application is not None:
            result.append((program, label, application))
    return result


class PresentationManager:
    def __init__(self, controller, provider=running_applications):
        self.controller = controller
        self.provider = provider
        self.queue = Queue(maxsize=32)
        self.stopping = threading.Event()
        self.lifecycle_lock = threading.Lock()
        self.thread = threading.Thread(target=self.run, daemon=True, name='Suishoukong-Office')
        self.thread.start()

    def call(self, method, *args):
        future = Future()
        with self.lifecycle_lock:
            if self.stopping.is_set():
                raise RuntimeError('演示控制服务已停止。')
            try:
                self.queue.put_nowait((future, method, args))
            except Full:
                raise RuntimeError('演示软件忙，请稍后重试。') from None
        try:
            return future.result(timeout=7)
        except CancelledError:
            raise RuntimeError('演示控制服务已停止。') from None
        except TimeoutError:
            future.cancel()
            raise RuntimeError('演示软件响应超时，请在电脑上确认操作结果后再重试。') from None

    def run(self):
        pythoncom = None
        try:
            if sys.platform == 'win32':
                import pythoncom
                pythoncom.CoInitialize()
            with tempfile.TemporaryDirectory(prefix='suishoukong-slides-') as directory:
                self.directory = Path(directory)
                self.cache = OrderedDict()
                while not self.stopping.is_set():
                    if pythoncom is not None:
                        pythoncom.PumpWaitingMessages()
                    try:
                        future, method, args = self.queue.get(timeout=0.2)
                    except Empty:
                        continue
                    if self.stopping.is_set():
                        future.cancel()
                        continue
                    if not future.set_running_or_notify_cancel():
                        continue
                    try:
                        result = getattr(self, '_' + method)(*args)
                    except Exception as error:
                        failure = error if isinstance(error, (ValueError, RuntimeError)) else RuntimeError(f'演示软件操作未完成，请检查演示窗口。{error}')
                        future.set_exception(failure)
                    else:
                        future.set_result(result)
        finally:
            with self.lifecycle_lock:
                self.stopping.set()
                self.reject_pending()
            if pythoncom is not None:
                pythoncom.CoUninitialize()

    def reject_pending(self):
        while True:
            try:
                future, _, _ = self.queue.get_nowait()
            except Empty:
                return
            try:
                future.set_exception(RuntimeError('演示控制服务已停止。'))
            except InvalidStateError:
                pass

    def close(self):
        with self.lifecycle_lock:
            self.stopping.set()
            self.reject_pending()
        self.thread.join(timeout=1)

    def documents(self):
        found = {}
        for program, label, application in self.provider():
            count = optional(lambda: int(application.Presentations.Count), 0)
            for index in range(1, count + 1):
                presentation = optional(lambda: application.Presentations.Item(index))
                if presentation is None:
                    continue
                name = optional(lambda: str(presentation.Name), f'演示文稿 {index}')
                full_name = str(optional(lambda: presentation.FullName) or name)
                # WPS ProgID aliases can return the same application and document.
                identity = label + '\0' + os.path.normcase(full_name)
                document_id = hashlib.sha256(identity.encode()).hexdigest()
                found[document_id] = {'id': document_id, 'name': name, 'app': label,
                                      'document': presentation, 'application': application}
        return found

    def resolve(self, document_id):
        document = self.documents().get(document_id)
        if document is None:
            raise ValueError('演示文稿已关闭或无法读取，请刷新后重新选择。')
        return document

    def window(self, document):
        return optional(lambda: document.Windows.Item(1))

    def show_window(self, record):
        show = optional(lambda: record['document'].SlideShowWindow)
        if show is not None:
            return show
        application = record['application']
        for index in range(1, optional(lambda: int(application.SlideShowWindows.Count), 0) + 1):
            candidate = optional(lambda: application.SlideShowWindows.Item(index))
            if candidate is not None and optional(lambda: candidate.Presentation.Name) == record['name']:
                return candidate
        return None

    def snapshot(self, record):
        document = record['document']
        total = optional(lambda: int(document.Slides.Count), 0)
        show = self.show_window(record)
        window = self.window(document)
        if show is not None:
            current = optional(lambda: int(show.View.Slide.SlideIndex))
        else:
            current = optional(lambda: int(window.View.Slide.SlideIndex))
            if current is None:
                current = optional(lambda: int(window.Selection.SlideRange.Item(1).SlideIndex))
        slides = []
        if current is not None:
            for position, index in [('previous', current - 1), ('current', current), ('next', current + 1)]:
                if not 1 <= index <= total:
                    slides.append({'position': position, 'index': None, 'title': ''})
                    continue
                title = optional(lambda: str(document.Slides.Item(index).Shapes.Title.TextFrame.TextRange.Text), '')
                slides.append({'position': position, 'index': index, 'title': title[:300]})
        return {'id': record['id'], 'name': record['name'], 'app': record['app'], 'current': current,
                'total': total, 'showing': show is not None, 'slides': slides}

    def _state(self, selected=''):
        documents = self.documents()
        record = documents.get(selected)
        return {'documents': [{'id': item['id'], 'name': item['name'], 'app': item['app']}
                              for item in documents.values()],
                'selected': self.snapshot(record) if record else None}

    def activate(self, record):
        show = self.show_window(record)
        window = show or self.window(record['document'])
        if window is None:
            raise RuntimeError('演示软件未提供文稿窗口，请使用窗口列表切换。')
        if show is None:
            window.Activate()
        hwnd = optional(lambda: int(window.HWND))
        if hwnd:
            self.controller.focus_office_window(hwnd)

    def _select(self, document_id):
        record = self.resolve(document_id)
        self.activate(record)
        return self.snapshot(record)

    def _action(self, document_id, action):
        if action not in {'page_previous', 'page_next', 'present_start', 'present_exit'}:
            raise ValueError('不支持的演示操作。')
        record = self.resolve(document_id)
        self.activate(record)
        document = record['document']
        show = self.show_window(record)
        if action == 'present_start':
            document.SlideShowSettings.Run()
        elif action == 'present_exit':
            if show is not None:
                show.View.Exit()
        elif show is not None:
            if action == 'page_next':
                show.View.Next()
            else:
                show.View.Previous()
        else:
            current = self.snapshot(record)['current']
            if current is None:
                self.controller.press(action)
            else:
                target = current + (1 if action == 'page_next' else -1)
                if 1 <= target <= document.Slides.Count:
                    self.window(document).View.GotoSlide(target)
        return self.snapshot(record)

    def _preview(self, document_id, index):
        record = self.resolve(document_id)
        document = record['document']
        if not 1 <= index <= int(document.Slides.Count):
            raise ValueError('幻灯片页码无效。')
        key = (document_id, index)
        cached = self.cache.get(key)
        if cached and time.monotonic() - cached[0] < 12:
            self.cache.move_to_end(key)
            return cached[1]
        width = optional(lambda: float(document.PageSetup.SlideWidth), 16)
        height = optional(lambda: float(document.PageSetup.SlideHeight), 9)
        image_height = max(64, min(720, round(480 * height / max(width, 1))))
        path = self.directory / f'{document_id}-{index}.png'
        document.Slides.Item(index).Export(str(path), 'PNG', 480, image_height)
        body = path.read_bytes()
        if not body.startswith(b'\x89PNG\r\n\x1a\n'):
            raise RuntimeError('演示软件未能生成预览图片。')
        self.cache[key] = (time.monotonic(), body)
        self.cache.move_to_end(key)
        while len(self.cache) > 24:
            old_key, _ = self.cache.popitem(last=False)
            try:
                (self.directory / f'{old_key[0]}-{old_key[1]}.png').unlink(missing_ok=True)
            except OSError:
                pass
        return body
