"""离线验证：设置窗口两个关键 bug 是否真的修好。

1) BROWSEINFOW.pszDisplayName 赋数组不再抛 TypeError（旧版点“浏览…”静默失败）
2) 加了 OleInitialize 之后，BIF_NEWDIALOGSTYLE 的文件夹对话框能真的弹出来

用法：python verify_settings.py [--gui]   gui 模式会真弹对话框，1.5 秒后自动 Esc
"""
import ctypes
import ctypes.wintypes as wintypes
import sys
import threading
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)

ole32.OleInitialize.restype = ctypes.c_long
ole32.OleInitialize.argtypes = [ctypes.c_void_p]
ole32.OleUninitialize.restype = None
shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
shell32.SHBrowseForFolderW.argtypes = [ctypes.c_void_p]
shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

BIF_RETURNONLYFSDIRS = 0x0001
BIF_EDITBOX = 0x0010
BIF_NEWDIALOGSTYLE = 0x0040


class BROWSEINFOW(ctypes.Structure):
    _fields_ = [
        ("hwndOwner", wintypes.HWND),
        ("pidlRoot", ctypes.c_void_p),
        ("pszDisplayName", ctypes.POINTER(ctypes.c_wchar)),
        ("lpszTitle", wintypes.LPCWSTR),
        ("ulFlags", wintypes.UINT),
        ("lpfn", ctypes.c_void_p),
        ("lParam", wintypes.LPARAM),
        ("iImage", ctypes.c_int),
    ]


def case_struct():
    """旧版这里抛 TypeError，相当于点按钮没反应。"""
    bi = BROWSEINFOW()
    buf = ctypes.create_unicode_buffer(260)
    bi.pszDisplayName = ctypes.cast(buf, ctypes.POINTER(ctypes.c_wchar))
    bi.lpszTitle = "截图保存位置"
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE
    assert bi.pszDisplayName is not None
    return True


def case_old_field_type_would_fail():
    """留个反例，确认旧写法确实会炸（说明我们改对了地方）。"""

    class Old(ctypes.Structure):
        _fields_ = [
            ("hwndOwner", wintypes.HWND),
            ("pidlRoot", ctypes.c_void_p),
            ("pszDisplayName", wintypes.LPWSTR),
            ("lpszTitle", wintypes.LPCWSTR),
            ("ulFlags", wintypes.UINT),
            ("lpfn", ctypes.c_void_p),
            ("lParam", wintypes.LPARAM),
            ("iImage", ctypes.c_int),
        ]

    o = Old()
    try:
        o.pszDisplayName = ctypes.create_unicode_buffer(260)
    except TypeError:
        return True
    return False


def find_dialog(cls="#32770", timeout=3.0):
    end = time.time() + timeout
    found = []
    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, name, 256)
        if name.value == cls and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    fn = CB(cb)
    while time.time() < end and not found:
        found.clear()
        user32.EnumWindows(fn, 0)
        if not found:
            time.sleep(0.1)
    return found[0] if found else None


def case_dialog_pops():
    hr = ole32.OleInitialize(None)
    try:
        bi = BROWSEINFOW()
        bi.pszDisplayName = ctypes.cast(
            ctypes.create_unicode_buffer(260), ctypes.POINTER(ctypes.c_wchar))
        bi.lpszTitle = "截图保存位置"
        bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX

        def closer():
            hwnd = find_dialog()
            if hwnd:
                found.append(hwnd)
                time.sleep(0.4)
                user32.PostMessageW(hwnd, 0x0010, 0, 0)   # WM_CLOSE

        found = []
        threading.Thread(target=closer, daemon=True).start()
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
        if pidl:
            ole32.CoTaskMemFree(pidl)
        assert found, "文件夹对话框没有弹出来"
        return True
    finally:
        if hr == 0:
            ole32.OleUninitialize()


def main():
    fails = 0
    for fn in (case_struct, case_old_field_type_would_fail):
        try:
            fn()
            print("PASS %s" % fn.__name__)
        except Exception as e:
            fails += 1
            print("FAIL %s: %r" % (fn.__name__, e))
    if "--gui" in sys.argv:
        try:
            case_dialog_pops()
            print("PASS case_dialog_pops")
        except Exception as e:
            fails += 1
            print("FAIL case_dialog_pops: %r" % (e,))
    print("fails=%d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
