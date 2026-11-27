import ctypes
import os
from typing import Callable, Optional

WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4


class WinFileDropHandler:
    """
    Zero-dependency native Windows WM_DROPFILES hook for Tkinter windows.
    Safe on both 32-bit and 64-bit Windows; cleanly restores WndProc on detach().
    """

    def __init__(self, tk_root, on_drop: Callable[[list[str]], None]):
        self._root = tk_root
        self._on_drop = on_drop
        self._hwnd: Optional[int] = None
        self._orig_wndproc = None
        self._new_wndproc_cb = None
        self._attached = False

    def attach(self) -> bool:
        if os.name != "nt" or self._attached:
            return False
        try:
            self._root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self._root.winfo_id())
            if not hwnd:
                hwnd = self._root.winfo_id()

            shell32 = ctypes.windll.shell32
            user32 = ctypes.windll.user32

            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            LRESULT = ctypes.c_ssize_t
            WPARAM = ctypes.c_size_t
            LPARAM = ctypes.c_ssize_t
            WNDPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_void_p, ctypes.c_uint, WPARAM, LPARAM)

            if is_64:
                set_wnd_long = user32.SetWindowLongPtrW
                set_wnd_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
                set_wnd_long.restype = ctypes.c_void_p
            else:
                set_wnd_long = user32.SetWindowLongW
                set_wnd_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
                set_wnd_long.restype = ctypes.c_long

            call_wnd_proc = user32.CallWindowProcW
            call_wnd_proc.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, WPARAM, LPARAM
            ]
            call_wnd_proc.restype = LRESULT

            shell32.DragAcceptFiles.argtypes = [ctypes.c_void_p, ctypes.c_bool]
            shell32.DragQueryFileW.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint
            ]
            shell32.DragQueryFileW.restype = ctypes.c_uint
            shell32.DragFinish.argtypes = [ctypes.c_void_p]

            def _wndproc(h, msg, wparam, lparam):
                if msg == WM_DROPFILES:
                    hdrop = ctypes.c_void_p(wparam)
                    paths: list[str] = []
                    try:
                        count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
                        for i in range(count):
                            length = shell32.DragQueryFileW(hdrop, i, None, 0)
                            buf = ctypes.create_unicode_buffer(length + 1)
                            shell32.DragQueryFileW(hdrop, i, buf, length + 1)
                            if buf.value:
                                paths.append(buf.value)
                    finally:
                        shell32.DragFinish(hdrop)
                    if paths:
                        try:
                            self._root.after(0, self._on_drop, paths)
                        except Exception:
                            pass
                    return 0
                return call_wnd_proc(self._orig_wndproc, h, msg, wparam, lparam)

            self._new_wndproc_cb = WNDPROC(_wndproc)
            cb_ptr = ctypes.cast(self._new_wndproc_cb, ctypes.c_void_p).value
            self._orig_wndproc = set_wnd_long(hwnd, GWLP_WNDPROC, cb_ptr)
            shell32.DragAcceptFiles(hwnd, True)
            self._hwnd = hwnd
            self._set_wnd_long = set_wnd_long
            self._attached = True
            return True
        except Exception:
            return False

    def detach(self) -> None:
        if not self._attached or not self._hwnd:
            return
        try:
            ctypes.windll.shell32.DragAcceptFiles(self._hwnd, False)
            if self._orig_wndproc:
                self._set_wnd_long(self._hwnd, GWLP_WNDPROC, self._orig_wndproc)
        except Exception:
            pass
        finally:
            self._attached = False
            self._hwnd = None
            self._orig_wndproc = None
            self._new_wndproc_cb = None
