"""驱动安装版设置窗口，验证“浏览…”和“确定”是否真的生效。

流程：
1. 给托盘窗口发 WM_OPEN_SETTINGS，等设置窗口出现；
2. 给 [浏览…] 发 BM_CLICK，等系统文件夹对话框 (#32770) 弹出，再关掉它；
3. 把路径框改成临时目录，点 [确定]，看 config.json 有没有写进去、目录有没有建出来；
4. 还原成原来的路径，收尾。

用法：python e2e_settings.py [--exe-dir ...]
"""
import ctypes
import ctypes.wintypes as W
import json
import os
import sys
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowW.restype = ctypes.c_void_p
user32.FindWindowExW.restype = ctypes.c_void_p
user32.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, W.LPCWSTR,
                                 W.LPCWSTR]
user32.GetWindow.restype = ctypes.c_void_p
user32.GetWindow.argtypes = [ctypes.c_void_p, W.UINT]
user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
user32.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
user32.GetDlgItem.restype = ctypes.c_void_p
user32.GetDlgItem.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.SendMessageW.restype = ctypes.c_void_p
user32.SendMessageW.argtypes = [ctypes.c_void_p, W.UINT, ctypes.c_void_p,
                                ctypes.c_void_p]
user32.PostMessageW.restype = W.BOOL
user32.PostMessageW.argtypes = [ctypes.c_void_p, W.UINT, ctypes.c_void_p,
                                ctypes.c_void_p]
user32.IsWindow.argtypes = [ctypes.c_void_p]
user32.GetClassNameW.argtypes = [ctypes.c_void_p, W.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [ctypes.c_void_p, W.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p,
                                            ctypes.POINTER(W.DWORD)]

WM_OPEN_SETTINGS = 0x8000 + 3
WM_COMMAND = 0x0111
WM_SETTEXT = 0x000C
WM_GETTEXT = 0x000D
WM_CLOSE = 0x0010
BM_CLICK = 0x00F5

CLS_SNIP = "SnipToolWindowClass"
CLS_DLG = "SnipToolSettingsClass"
IDC_PATH = 1001
IDC_BROWSE = 1002
IDC_OK = 1004
IDC_CANCEL = 1005

EXE_DIR = os.environ.get("SNIPTOOL_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Programs", "SnipTool")
CFG = os.path.join(EXE_DIR, "config.json")
LOG = os.path.join(EXE_DIR, "snip.log")


def cls_of(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def text_of(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 2)
    user32.GetWindowTextW(hwnd, buf, n + 2)
    return buf.value


def wait_for(fn, timeout=6.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


def wait_dialog(cls):
    def probe():
        h = user32.FindWindowW(cls, None)
        return h or None
    return wait_for(probe)


def all_dialogs():
    """当前所有可见的 #32770 对话框。"""
    found = []
    CB = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and cls_of(hwnd) == "#32770":
            found.append(hwnd)
        return True

    user32.EnumWindows(CB(cb), 0)
    return found


def wait_new_dialog(before, timeout=6.0):
    """等一个点击前不存在、点击后新出现的 #32770。"""
    end = time.time() + timeout
    while time.time() < end:
        for h in all_dialogs():
            if h not in before:
                return h
        time.sleep(0.05)
    return None


def open_settings(tray):
    user32.PostMessageW(tray, WM_OPEN_SETTINGS, None, None)
    return wait_dialog(CLS_DLG)


def close_settings(dlg):
    if dlg and user32.IsWindow(dlg):
        btn = user32.GetDlgItem(dlg, IDC_CANCEL)
        if btn:
            user32.PostMessageW(btn, BM_CLICK, None, None)
        else:
            user32.PostMessageW(dlg, WM_CLOSE, None, None)
    time.sleep(0.4)


def log_size():
    try:
        return os.path.getsize(LOG)
    except OSError:
        return 0


def read_new_log(mark):
    try:
        with open(LOG, "r", encoding="utf-8", errors="replace") as f:
            f.seek(mark)
            return f.read()
    except OSError:
        return ""


def main():
    fails = []

    tray = None
    for _ in range(20):
        tray = user32.FindWindowExW(ctypes.c_void_p(-3), None, CLS_SNIP,
                                    "SnipToolTray")
        if tray:
            break
        time.sleep(0.2)
    if not tray:
        print("FAIL 找不到托盘窗口，程序没在跑？")
        return 1
    print("tray hwnd=%s" % tray)

    # 旧配置留底
    old_dir = None
    if os.path.exists(CFG):
        try:
            old_dir = json.load(open(CFG, encoding="utf-8")).get("save_dir")
        except Exception:
            pass

    dlg = open_settings(tray)
    if not dlg:
        print("FAIL 设置窗口没打开")
        return 1
    print("PASS 设置窗口打开 hwnd=%s" % dlg)

    # 1) 浏览按钮：能不能弹出系统文件夹对话框
    mark = log_size()
    btn = user32.GetDlgItem(dlg, IDC_BROWSE)
    if not btn:
        print("FAIL 找不到 [浏览…] 按钮")
        return 1
    before = all_dialogs()
    user32.PostMessageW(btn, BM_CLICK, None, None)
    shell = wait_new_dialog(before)
    new_log = read_new_log(mark)
    if shell:
        print("PASS 浏览弹出了文件夹对话框 hwnd=%s" % shell)
        user32.PostMessageW(shell, WM_CLOSE, None, None)
        time.sleep(0.9)
        again = [h for h in all_dialogs() if h not in before]
        if again:
            fails.append("关掉对话框后又自动弹了一个：%s" % again)
        else:
            print("PASS 取消后没有重复弹框")
    else:
        fails.append("浏览没弹出文件夹对话框")
    if "Traceback" in new_log:
        fails.append("浏览过程中仍有异常：\n" + new_log.strip()[-400:])
    else:
        print("PASS 浏览过程无异常")

    if not user32.IsWindow(dlg):
        dlg = open_settings(tray)
        if not dlg:
            print("FAIL 设置窗口被关掉了，重开失败")
            return 1

    # 2) 路径框改成临时目录 + 确定，看是否真的生效
    tmp = os.path.join(os.environ["TEMP"], "snip_dir_test")
    if os.path.isdir(tmp):
        try:
            os.rmdir(tmp)
        except OSError:
            pass
    edit = user32.GetDlgItem(dlg, IDC_PATH)
    buf = ctypes.create_unicode_buffer(tmp)
    user32.SendMessageW(edit, WM_SETTEXT, None, ctypes.cast(
        buf, ctypes.c_void_p))
    time.sleep(0.2)
    ok = user32.GetDlgItem(dlg, IDC_OK)
    user32.PostMessageW(ok, BM_CLICK, None, None)
    time.sleep(1.0)

    cfg_dir = None
    if os.path.exists(CFG):
        try:
            cfg_dir = json.load(open(CFG, encoding="utf-8")).get("save_dir")
        except Exception as e:
            fails.append("config.json 读不出来: %r" % (e,))
    if cfg_dir == tmp:
        print("PASS 确定后写进 config.json: %s" % cfg_dir)
    else:
        fails.append("config.json 里 save_dir=%r，期望 %r" % (cfg_dir, tmp))
    if os.path.isdir(tmp):
        print("PASS 目标目录已创建")
    else:
        fails.append("目标目录没创建")

    # 3) 还原
    if user32.IsWindow(dlg):
        close_settings(dlg)
    dlg = open_settings(tray)
    if dlg:
        restore = old_dir or os.path.join(os.path.expanduser("~"),
                                          "Pictures", "Screenshots")
        edit = user32.GetDlgItem(dlg, IDC_PATH)
        buf = ctypes.create_unicode_buffer(restore)
        user32.SendMessageW(edit, WM_SETTEXT, None, ctypes.cast(
            buf, ctypes.c_void_p))
        time.sleep(0.2)
        ok = user32.GetDlgItem(dlg, IDC_OK)
        user32.PostMessageW(ok, BM_CLICK, None, None)
        time.sleep(0.8)
        print("info 已还原为 %s" % restore)
    try:
        os.rmdir(tmp)
    except OSError:
        pass

    print("-" * 40)
    if fails:
        for f in fails:
            print("FAIL " + f)
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
