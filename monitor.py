"""Windows directory notifications for one running private Unity copy."""
import ctypes as c
from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR
import threading
import time

kernel = c.WinDLL('kernel32', use_last_error=True)


def api(name, result, *args):
    fn = getattr(kernel, name)
    fn.argtypes = args
    fn.restype = result
    return fn


first = api('FindFirstChangeNotificationW', HANDLE, LPCWSTR, BOOL, DWORD)
rearm = api('FindNextChangeNotification', BOOL, HANDLE)
release = api('FindCloseChangeNotification', BOOL, HANDLE)
create = api('CreateEventW', HANDLE, c.c_void_p, BOOL, BOOL, LPCWSTR)
signal = api('SetEvent', BOOL, HANDLE)
close = api('CloseHandle', BOOL, HANDLE)
wait = api('WaitForMultipleObjects', DWORD, DWORD, c.POINTER(HANDLE), BOOL, DWORD)
DIRECTORY_NAME = 2
CHANGES = 1 | DIRECTORY_NAME | 8 | 16  # Names, size, last write.
QUIET = 2


class Monitor:
    def __init__(self):
        self.handles = {}
        self.stop = None
        self.thread = None
        self.changed = self.checked = None
        self.failed = False
        self.retry = 0

    def fallback(self):
        self.changed = time.monotonic() - 60
        self.failed = True
        print('File notifications unavailable, using 60s checks:', c.get_last_error(), flush=True)

    def add(self, path, recursive=True, directories_only=False):
        key = (path.resolve(), recursive)
        if self.failed or key in self.handles:
            return
        handle = first(str(key[0]), recursive, DIRECTORY_NAME if directories_only else CHANGES)
        if handle == HANDLE(-1).value:
            self.fallback()
        else:
            self.handles[key] = handle

    def start(self):
        if self.failed:
            return
        self.stop = create(None, True, False, None)
        if not self.stop:
            self.fallback()
            return
        self.thread = threading.Thread(target=self.listen, daemon=True)
        self.thread.start()

    def listen(self):
        count = len(self.handles) + 1
        handles = (HANDLE * count)(self.stop, *self.handles.values())
        while True:
            index = wait(count, handles, False, 0xffffffff)
            if index == 0:
                return
            if index >= count or not rearm(handles[index]):
                self.fallback()
                return
            self.changed = time.monotonic()

    def due(self):
        if time.monotonic() < self.retry:
            return False
        stamp = self.changed
        if self.failed:
            return time.monotonic() - (self.checked or stamp) >= 60
        return stamp is not None and stamp != self.checked and time.monotonic() - stamp >= QUIET

    def close(self):
        if self.stop:
            signal(self.stop)
            self.thread.join()
            close(self.stop)
        for handle in self.handles.values():
            release(handle)
