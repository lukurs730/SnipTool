"""驱动安装版验证「长截图开关」：关掉后工具条只剩复制/保存，空格给提示。

1. 托盘 -> 设置，把「启用长截图（实验性）」点掉，确定；
2. 读 config.json，确认 long_enabled=false；
3. 给应用线程发 WM_HOTKEY 开始截图，在遮罩上模拟拖框，截屏看工具条；
4. 按空格，截屏看提示；Esc 退出截图；
5. 再把开关点回来，确认配置恢复 true。

用法：python e2e_long_toggle.py
"""
import ctypes
import ctypes.wintypes as W
import json
import os
import sys
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)


def _fn(name, restype, argtypes):
    f = getattr(user32, name)
    f.restype = restype
    f.argtypes = argtypes
    return f


FindWindowW = _fn("FindWindowW", ctypes.c_void_p, [W.LPCWSTR, W.LPCWSTR])
GetDlgItem = _fn("GetDlgItem", ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_int])
SendMessageW = _fn("SendMessageW", ctypes.c_void_p,
                   [ctypes.c_void_p, W.UINT, ctypes.c_void_p,
                    ctypes.c_void_p])
PostMessageW = _fn("PostMessageW", W.BOOL,
                   [ctypes.c_void_p, W.UINT, ctypes.c_void_p,
                    ctypes.c_void_p])
PostThreadMessageW = _fn("PostThreadMessageW", W.BOOL,
                         [W.DWORD, W.UINT, ctypes.c_void_p,
                          ctypes.c_void_p])
IsWindow = _fn("IsWindow", W.BOOL, [ctypes.c_void_p])
GetWindowThreadProcessId = _fn("GetWindowThreadProcessId", W.DWORD,
                               [ctypes.c_void_p, ctypes.POINTER(W.DWORD)])
GetWindowTextW = _fn("GetWindowTextW", ctypes.c_int,
                     [ctypes.c_void_p, W.LPWSTR, ctypes.c_int])
GetWindowTextLengthW = _fn("GetWindowTextLengthW", ctypes.c_int,
                           [ctypes.c_void_p])

WM_OPEN_SETTINGS = 0x8000 + 3
WM_HOTKEY = 0x0312
WM_KEYDOWN = 0x0100
WM_LBUTTONDOWN = 0x0201
WM_MOUSEMOVE = 0x0200
WM_LBUTTONUP = 0x0202
BM_CLICK = 0x00F5
BM_GETCHECK = 0x00F0
BM_SETCHECK = 0x00F1
VK_ESCAPE = 0x1B
VK_SPACE = 0x20

IDC_LONG = 1009
IDC_OK = 1004
IDC_CANCEL = 1005

CLS_SNIP = "SnipToolWindowClass"
CLS_DLG = "SnipToolSettingsClass"
WND_OVERLAY = "SnipToolOverlay"

EXE_DIR = os.environ.get("SNIPTOOL_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Programs", "SnipTool")
CFG = os.path.join(EXE_DIR, "config.json")
SHOT_DIR = os.path.dirname(os.path.abspath(__file__))


def wait_for(fn, timeout=6.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


def cfg_long():
    try:
        with open(CFG, encoding="utf-8") as f:
            return json.load(f).get("long_enabled")
    except Exception:
        return None


def open_settings(tray):
    PostMessageW(tray, WM_OPEN_SETTINGS, None, None)
    return wait_for(lambda: FindWindowW(CLS_DLG, None))


def close_settings(dlg, ok=True):
    if not dlg or not IsWindow(dlg):
        return
    btn = GetDlgItem(dlg, IDC_OK if ok else IDC_CANCEL)
    PostMessageW(btn, BM_CLICK, None, None)
    time.sleep(0.8)


def set_long(tray, want):
    """打开设置，把复选框调成 want，点确定。"""
    dlg = open_settings(tray)
    if not dlg:
        return False
    cb = GetDlgItem(dlg, IDC_LONG)
    if not cb:
        close_settings(dlg, ok=False)
        return False
    cur = int(SendMessageW(cb, BM_GETCHECK, None, None) or 0) == 1
    if cur != want:
        PostMessageW(cb, BM_CLICK, None, None)   # 真点一下，走和用户一样的路径
        time.sleep(0.3)
        cur = int(SendMessageW(cb, BM_GETCHECK, None, None) or 0) == 1
        if cur != want:
            close_settings(dlg, ok=False)
            return False
    close_settings(dlg)
    return True


def shot(name):
    from PIL import ImageGrab
    p = os.path.join(SHOT_DIR, name)
    ImageGrab.grab(all_screens=True).save(p)
    return p


def lparam(x, y):
    return ctypes.c_void_p((y << 16) | (x & 0xFFFF))


def main():
    fails = []
    tray = wait_for(lambda: FindWindowW(CLS_SNIP, "SnipToolTray"), 4.0)
    if not tray:
        print("FAIL 找不到托盘窗口")
        return 1
    tid = GetWindowThreadProcessId(tray, None)
    stale = FindWindowW(CLS_SNIP, WND_OVERLAY)
    if stale:
        PostMessageW(stale, WM_KEYDOWN, ctypes.c_void_p(VK_ESCAPE), None)
        time.sleep(0.6)
        print("info 清掉了残留的截图遮罩")
    before = cfg_long()
    print("info long_enabled 原值 = %r" % (before,))

    # ---- 关掉长截图
    if not set_long(tray, False):
        print("FAIL 无法把开关点掉")
        return 1
    v = cfg_long()
    if v is False:
        print("PASS 设置写盘 long_enabled=False")
    else:
        fails.append("配置里 long_enabled=%r" % (v,))

    # ---- 开始截图，拖一个框，看工具条
    PostThreadMessageW(tid, WM_HOTKEY, ctypes.c_void_p(1), None)
    ov = wait_for(lambda: FindWindowW(CLS_SNIP, WND_OVERLAY), 4.0)
    if not ov:
        fails.append("截图遮罩没出现")
    else:
        time.sleep(0.6)
        PostMessageW(ov, WM_LBUTTONDOWN, ctypes.c_void_p(1), lparam(300, 200))
        time.sleep(0.1)
        PostMessageW(ov, WM_MOUSEMOVE, ctypes.c_void_p(1), lparam(700, 520))
        time.sleep(0.1)
        PostMessageW(ov, WM_MOUSEMOVE, ctypes.c_void_p(1), lparam(900, 700))
        time.sleep(0.15)
        PostMessageW(ov, WM_LBUTTONUP, None, lparam(900, 700))
        time.sleep(0.5)
        print("shot %s" % shot("verify_tb_off.png"))
        # 空格：应当提示「长截图已在设置里关闭」
        PostMessageW(ov, WM_KEYDOWN, ctypes.c_void_p(VK_SPACE), None)
        time.sleep(0.4)
        print("shot %s" % shot("verify_space_off.png"))
        PostMessageW(ov, WM_KEYDOWN, ctypes.c_void_p(VK_ESCAPE), None)
        time.sleep(0.6)
        if IsWindow(ov):
            fails.append("Esc 没能退出截图")
        else:
            print("PASS Esc 正常退出")

    # ---- 打开长截图，回归确认工具条恢复四个按钮
    if not set_long(tray, True):
        fails.append("无法把开关点回来")
    else:
        v = cfg_long()
        if v is True:
            print("PASS 已恢复 long_enabled=True")
        else:
            fails.append("恢复后配置 long_enabled=%r" % (v,))
        PostThreadMessageW(tid, WM_HOTKEY, ctypes.c_void_p(1), None)
        ov = wait_for(lambda: FindWindowW(CLS_SNIP, WND_OVERLAY), 4.0)
        if ov:
            time.sleep(0.6)
            PostMessageW(ov, WM_LBUTTONDOWN, ctypes.c_void_p(1),
                         lparam(300, 200))
            time.sleep(0.1)
            PostMessageW(ov, WM_MOUSEMOVE, ctypes.c_void_p(1),
                         lparam(700, 520))
            time.sleep(0.1)
            PostMessageW(ov, WM_MOUSEMOVE, ctypes.c_void_p(1),
                         lparam(900, 700))
            time.sleep(0.15)
            PostMessageW(ov, WM_LBUTTONUP, None, lparam(900, 700))
            time.sleep(0.5)
            print("shot %s" % shot("verify_tb_on.png"))
            PostMessageW(ov, WM_KEYDOWN, ctypes.c_void_p(VK_ESCAPE), None)
            time.sleep(0.5)
        else:
            fails.append("重新打开截图失败")

    print("-" * 40)
    for f in fails:
        print("FAIL " + f)
    if not fails:
        print("ALL PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
