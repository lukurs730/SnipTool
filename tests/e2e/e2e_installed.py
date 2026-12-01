# -*- coding: utf-8 -*-
"""端到端驱动「安装版 exe」跑一次真实长截图。

不插桩、不改产品代码：用真实入口链路
    WM_HOTKEY(1) -> 选区层 -> WM_MOUSEMOVE 悬停 -> WM_KEYDOWN(VK_SPACE)
方向键 / Enter 由 keybd_event 注入，被产品自己的低级键盘钩子消费。

用法: python e2e_installed.py [down|up] [--keep]
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

u = ctypes.windll.user32
k = ctypes.windll.kernel32

u.FindWindowW.restype = wintypes.HWND
u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
u.PostThreadMessageW.restype = wintypes.BOOL
u.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM]
u.PostMessageW.restype = wintypes.BOOL
u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                           wintypes.WPARAM, wintypes.LPARAM]
u.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.UINT,
                          ctypes.c_size_t]
u.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                          wintypes.DWORD, wintypes.DWORD]
u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
u.IsWindowVisible.argtypes = [wintypes.HWND]
u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

WM_HOTKEY = 0x0312
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
MOUSEEVENTF_WHEEL = 0x0800
VK_SPACE = 0x20
VK_DOWN, VK_UP, VK_RETURN = 0x28, 0x26, 0x0D
DRAG = []

CLS = "SnipToolWindowClass"
WND_TRAY = "SnipToolTray"
WND_OVERLAY = "SnipToolOverlay"

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))          # 仓库根目录
EXE_DIR = os.environ.get("SNIPTOOL_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Programs", "SnipTool")
EXE = os.environ.get("SNIPTOOL_EXE") or os.path.join(EXE_DIR, "SnipTool.exe")
SRC = "--src" in sys.argv
LOG = os.path.join(ROOT if SRC else os.path.dirname(EXE), "snip.log")


def logsize():
    try:
        return os.path.getsize(LOG)
    except OSError:
        return 0


def read_from(pos):
    try:
        with open(LOG, "rb") as f:
            f.seek(pos)
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


def wait_log(pos, needle, timeout):
    t0 = time.time()
    acc = ""
    while time.time() - t0 < timeout:
        acc += read_from(pos + len(acc.encode("utf-8")))
        if needle in acc:
            return True, acc
        time.sleep(0.12)
    return False, acc


def find_target():
    """找目标窗口：默认挑面积最大的普通窗口，可用 --title 指定关键字。"""
    want = None
    if "--title" in sys.argv:
        want = sys.argv[sys.argv.index("--title") + 1]
    found = []
    CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, l):
        if not u.IsWindowVisible(h):
            return True
        n = u.GetWindowTextLengthW(h)
        if n == 0:
            return True
        b = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(h, b, n + 1)
        title = b.value.strip()
        if want:
            if want.lower() not in title.lower():
                return True
        elif cls_of(h) in ("Shell_TrayWnd", "Progman", "WorkerW"):
            return True
        r = wintypes.RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        w, hgt = r.right - r.left, r.bottom - r.top
        if w < (400 if want else 1200) or hgt < 300:
            return True
        found.append((h, r.left, r.top, r.right, r.bottom))
        return True

    u.EnumWindows(CB(cb), 0)
    if not found:
        return None
    if not want:
        found.sort(key=lambda t: (t[3] - t[1]) * (t[4] - t[2]), reverse=True)
    return found[0]


def cls_of(hwnd):
    b = ctypes.create_unicode_buffer(64)
    u.GetClassNameW(hwnd, b, 64)
    return b.value


def pythonw():
    """找 pythonw.exe：环境变量优先，其次当前解释器同级，最后扫常见安装目录。"""
    env = os.environ.get("SNIPTOOL_PYTHONW")
    if env and os.path.isfile(env):
        return env
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.isfile(cand):
        return cand
    roots = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python"),
             os.path.join(os.environ.get("ProgramFiles", ""), "Python")]
    for root in roots:
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root), reverse=True):
            cand = os.path.join(root, name, "pythonw.exe")
            if os.path.isfile(cand):
                return cand
    return "pythonw.exe"


def ensure_running():
    tray = u.FindWindowW(CLS, WND_TRAY)
    if tray:
        print("app already running, tray=%s" % tray)
        return tray, None
    if SRC:
        cmd, cwd = [pythonw(), os.path.join(ROOT, "snip.pyw")], ROOT
    else:
        cmd, cwd = [EXE], os.path.dirname(EXE)
    print("launching %s" % " ".join(cmd))
    p = subprocess.Popen(cmd, cwd=cwd, close_fds=True)
    t0 = time.time()
    while time.time() - t0 < 25:
        tray = u.FindWindowW(CLS, WND_TRAY)
        if tray:
            print("app started, tray=%s (pid=%s)" % (tray, p.pid))
            return tray, p
        time.sleep(0.25)
    raise SystemExit("app did not start")


def scroll_to_bottom(cx, cy, notches=40):
    u.SetCursorPos(cx, cy)
    time.sleep(0.2)
    for _ in range(notches):
        u.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, (-120) & 0xFFFFFFFF, 0)
        time.sleep(0.03)
    time.sleep(0.9)


def toolbar_button(sel, name, vrect):
    """按选区反算工具条按钮中心（overlay 本地坐标），和 snip.pyw 的布局一致。"""
    vx, vy, vw, vh = vrect
    pad, gap, bh = 6, 4, 36
    items = [("copy", 56), ("save", 56), ("long_down", 88), ("long_up", 88)]
    tw = pad * 2 + sum(w for _k, w in items) + gap * (len(items) - 1)
    th = bh + pad * 2
    ly1, lx2, ly2 = sel[1] - vy, sel[2] - vx, sel[3] - vy
    bx = min(max(8, lx2 - tw), max(8, vw - tw - 8))
    by = ly2 + 8
    if by + th > vh - 8:
        by = ly1 - th - 8
    by = max(8, by)
    cx = bx + pad
    for key, w in items:
        if key == name:
            return cx + w // 2, by + pad + bh // 2
        cx += w + gap
    raise SystemExit("unknown toolbar button: " + name)


def main():
    direction = "up" if "up" in sys.argv else "down"
    keep = "--keep" in sys.argv
    drag = None
    if "--drag" in sys.argv:
        drag = [int(v) for v in sys.argv[sys.argv.index("--drag") + 1].split(",")]
    DRAG[:] = drag or []
    vk = VK_UP if direction == "up" else VK_DOWN

    tray, proc = ensure_running()
    tw = find_target()
    if not tw:
        raise SystemExit("no target window found（用 --title 指定窗口标题关键字）")
    hwnd, x1, y1, x2, y2 = tw
    print("target hwnd=%s rect=(%d,%d,%d,%d)" % (hwnd, x1, y1, x2, y2))
    if "--title" in sys.argv:
        u.SetForegroundWindow(hwnd)
        time.sleep(0.6)

    if direction == "up" and "--no-prescroll" not in sys.argv:
        scroll_to_bottom((x1 + x2) // 2, (y1 + y2) // 2)
        print("pre-scrolled to bottom")

    pos = logsize()

    tid = u.GetWindowThreadProcessId(tray, None)
    ok = u.PostThreadMessageW(tid, WM_HOTKEY, 1, 0)
    print("post WM_HOTKEY tid=%s ok=%s" % (tid, bool(ok)))

    t0 = time.time()
    ov = None
    while time.time() - t0 < 8:
        ov = u.FindWindowW(CLS, WND_OVERLAY)
        if ov:
            break
        time.sleep(0.1)
    if not ov:
        raise SystemExit("overlay did not appear")
    print("overlay=%s" % ov)

    r = wintypes.RECT()
    u.GetWindowRect(ov, ctypes.byref(r))
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    lx, ly = cx - r.left, cy - r.top
    u.SetCursorPos(cx, cy)
    u.PostMessageW(ov, WM_MOUSEMOVE, 0, (ly << 16) | (lx & 0xFFFF))
    print("hover point screen=(%d,%d) local=(%d,%d)" % (cx, cy, lx, ly))
    time.sleep(0.55)

    button = None
    if "--button" in sys.argv:
        button = sys.argv[sys.argv.index("--button") + 1]
    key_space = ("--key" in sys.argv
                 and sys.argv[sys.argv.index("--key") + 1] == "space")
    want_long = (button in ("long_down", "long_up")
                 or "--space" in sys.argv or key_space)

    sel = None
    if "--space" in sys.argv:
        # 兼容旧路径：空格出预填框 -> 拖动改框 -> 回车确认
        u.PostMessageW(ov, WM_KEYDOWN, VK_SPACE, 0)
        print("post SPACE (show long box)")
        time.sleep(0.4)
        if DRAG:
            d1x, d1y = DRAG[0] - r.left, DRAG[1] - r.top
            d2x, d2y = DRAG[2] - r.left, DRAG[3] - r.top
            u.PostMessageW(ov, WM_LBUTTONDOWN, 1, (d1y << 16) | (d1x & 0xFFFF))
            time.sleep(0.12)
            for k in range(1, 6):
                mx = d1x + (d2x - d1x) * k // 5
                my = d1y + (d2y - d1y) * k // 5
                u.PostMessageW(ov, WM_MOUSEMOVE, 1, (my << 16) | (mx & 0xFFFF))
                time.sleep(0.06)
            u.PostMessageW(ov, WM_LBUTTONUP, 0, (d2y << 16) | (d2x & 0xFFFF))
            sel = tuple(DRAG)
            print("dragged box screen=%s" % (DRAG,))
            time.sleep(0.35)
        u.PostMessageW(ov, WM_KEYDOWN, VK_RETURN, 0)
        print("post RETURN (confirm box)")
    else:
        if DRAG:
            d1x, d1y = DRAG[0] - r.left, DRAG[1] - r.top
            d2x, d2y = DRAG[2] - r.left, DRAG[3] - r.top
            u.PostMessageW(ov, WM_LBUTTONDOWN, 1, (d1y << 16) | (d1x & 0xFFFF))
            time.sleep(0.12)
            for k in range(1, 6):
                mx = d1x + (d2x - d1x) * k // 5
                my = d1y + (d2y - d1y) * k // 5
                u.PostMessageW(ov, WM_MOUSEMOVE, 1, (my << 16) | (mx & 0xFFFF))
                time.sleep(0.06)
            u.PostMessageW(ov, WM_LBUTTONUP, 0, (d2y << 16) | (d2x & 0xFFFF))
            sel = tuple(DRAG)
            print("dragged box screen=%s" % (DRAG,))
        else:
            u.PostMessageW(ov, WM_LBUTTONDOWN, 1, (ly << 16) | (lx & 0xFFFF))
            time.sleep(0.08)
            u.PostMessageW(ov, WM_LBUTTONUP, 0, (ly << 16) | (lx & 0xFFFF))
            sel = (x1, y1, x2, y2)
            print("clicked window -> toolbar")
        time.sleep(0.5)

        if "--snap" in sys.argv:
            from PIL import ImageGrab
            ImageGrab.grab(all_screens=True).save("toolbar_check.png")
            print("saved toolbar_check.png")

        if button:
            bx, by = toolbar_button(
                sel, button,
                (r.left, r.top, r.right - r.left, r.bottom - r.top))
            u.PostMessageW(ov, WM_LBUTTONDOWN, 1, (by << 16) | (bx & 0xFFFF))
            time.sleep(0.06)
            u.PostMessageW(ov, WM_LBUTTONUP, 0, (by << 16) | (bx & 0xFFFF))
            print("clicked toolbar %s at local=(%d,%d)" % (button, bx, by))
        elif key_space:
            u.PostMessageW(ov, WM_KEYDOWN, VK_SPACE, 0)
            print("post SPACE (long from selection)")
        else:
            u.PostMessageW(ov, WM_KEYDOWN, VK_RETURN, 0)
            print("post RETURN (copy selection)")

    if not want_long:
        marker = "saved C:" if button == "save" else "copied size="
        hit2, acc3 = wait_log(pos, marker, 20)
        if "--snap-after" in sys.argv:
            from PIL import ImageGrab
            ImageGrab.grab(all_screens=True).save("toast_check.png")
        print("---- done log ----\n" + acc3.strip()[-1200:] + "\n------------------")
        return 0 if hit2 else 3

    hit, acc = wait_log(pos, "long start rect=", 8)
    print("---- log ----\n" + acc.strip() + "\n-------------")
    if not hit:
        raise SystemExit("long capture did not start")

    if "--space" in sys.argv:
        time.sleep(0.45)
        u.keybd_event(vk, 0, 0, 0)
        time.sleep(0.06)
        u.keybd_event(vk, 0, 2, 0)
        print("injected direction key 0x%02X" % vk)
    else:
        print("direction preset by toolbar button")

    print("waiting for auto scroll to finish ...")
    t0 = time.time()
    acc2 = ""
    done = False
    while time.time() - t0 < 200:
        acc2 += read_from(pos + len(acc.encode()) + len(acc2.encode()))
        if "long auto stop" in acc2:
            last_flip = acc2.rfind("edge at start, flip")
            last_stop = acc2.rfind("long auto stop")
            # 起手到边会自动换方向，第一次 auto stop 是换向前的，别当结束
            if last_flip < 0 or last_stop > last_flip:
                done = True
                break
        time.sleep(0.3)
    print("---- scroll log ----\n" + acc2.strip()[-2000:] + "\n--------------------")
    if not done:
        print("auto scroll did not stop in time")

    # 方案 B：滚完自动保存，不需要再按回车
    hit2, acc3 = wait_log(pos, "saved C:", 25)
    if "--snap-after" in sys.argv:
        from PIL import ImageGrab
        ImageGrab.grab(all_screens=True).save("toast_check.png")
    print("---- save log ----\n" + acc3.strip()[-1500:] + "\n------------------")

    if not keep and proc is not None:
        pass
    return 0 if hit2 else 3


if __name__ == "__main__":
    sys.exit(main())
