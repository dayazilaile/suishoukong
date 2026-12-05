"""Windows notification-area icon. UI actions are delivered to Tk through a queue."""
import threading


class TrayIcon:
    def __init__(self, callback, version):
        from PIL import Image, ImageDraw
        import pystray
        image = Image.new('RGBA', (64, 64))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((2, 2, 62, 62), radius=14, fill='#101315')
        draw.rounded_rectangle((12, 14, 40, 38), radius=3, outline='#c0f17d', width=4)
        draw.rounded_rectangle((24, 27, 52, 51), radius=3, fill='#101315', outline='#c0f17d', width=4)
        menu = pystray.Menu(pystray.MenuItem('打开随手控', lambda *_: callback('show'), default=True),
                            pystray.MenuItem('退出随手控', lambda *_: callback('exit')))
        self.icon = pystray.Icon('Suishoukong', image, f'随手控 v{version}', menu)
        self.ready = threading.Event()
        self.error = None
        self.thread = None

    def start(self):
        def setup(icon):
            icon.visible = True
            self.ready.set()

        def run():
            try:
                self.icon.run(setup=setup)
            except Exception as error:
                self.error = error
                self.ready.set()
        self.thread = threading.Thread(target=run, daemon=True, name='Suishoukong-Tray')
        self.thread.start()
        return self.ready.wait(timeout=2) and self.error is None

    def stop(self):
        self.icon.stop()
        if self.thread:
            self.thread.join(timeout=2)
