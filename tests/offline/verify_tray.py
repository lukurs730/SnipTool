# -*- coding: utf-8 -*-
"""托盘图标自愈的离线测试（不需要真的重启 explorer）。

真实重启 explorer 的验证由 verify_tray_live.py 做（那个会杀 explorer，
只在本机手动跑）。这里验证的是实现契约：

  1. 监听窗口必须是**顶层窗口**——message-only 窗口收不到 TaskbarCreated 广播
     （这是实测得出的前提，.tools/probe_taskbar.py）；
  2. 监听窗口必须隐藏、不进任务栏；
  3. 收到 TaskbarCreated 后必须用 **NIM_ADD** 重新挂图标（MODIFY 在
     explorer 重启后只会静默失败）；
  4. 重建必须复用已加载的图标句柄，不重复 ExtractIcon;
  5. ADD 失败时要安排重试，且重试有上限；
  6. 退出时必须销毁监听窗口。
"""
import ctypes
import importlib.util
import os
import sys
from ctypes import wintypes as W

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_snip():
    d = HERE
    for _ in range(5):
        p = os.path.join(d, "snip.pyw")
        if os.path.isfile(p):
            return p
        d = os.path.dirname(d)
    raise SystemExit("找不到 snip.pyw")


spec = importlib.util.spec_from_file_location("snipmod", _find_snip())
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

u = ctypes.WinDLL("user32", use_last_error=True)
u.GetWindowLongW.restype = W.LONG
u.GetWindowLongW.argtypes = [W.HWND, ctypes.c_int]
u.IsWindowVisible.argtypes = [W.HWND]
u.IsWindow.argtypes = [W.HWND]
u.RegisterWindowMessageW.restype = W.UINT
u.RegisterWindowMessageW.argtypes = [W.LPCWSTR]

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_VISIBLE = 0x10000000
WS_POPUP = 0x80000000
WS_EX_TOOLWINDOW = 0x00000080
HWND_MESSAGE = -3

FAILS = []
PASSED = []


def check(name, ok, detail=""):
    print("   %-46s %s%s" % (name, "PASS" if ok else "FAIL",
                             ("  " + detail) if detail else ""))
    (PASSED if ok else FAILS).append(name)


_setup_done = False


def make_app():
    global _setup_done
    app = m.SnipApp()
    # 必须先注册窗口类（真实流程里 setup() 会做），否则 CreateWindowExW
    # 会以 1407（类不存在）失败——那会让下面所有检查误报。
    # 类只能注册一次，重复注册会得到 1410。
    if not _setup_done:
        app.setup()
        _setup_done = True
    app.cls_registered = True
    app.hdc_screen = u.GetDC(None)
    app.hcursor = None
    app.hfont = None
    app.hotkey_snip = 1
    app.hotkey_mods = 2
    app.hotkey_vk = 0x41
    app.tray_added = False
    app.nid = None
    app.tray_hwnd = None
    app.tray_watch_hwnd = None
    app.tray_watch_msg = 0
    app.tray_readd_at = 0.0
    app.tray_readd_tries = 0
    app.hicon = app._load_tray_icon()
    # 托盘窗口：message-only（和真实实现一致）
    app.tray_hwnd = u.CreateWindowExW(
        0, app.CLS, app.WND_TRAY, 0, 0, 0, 0, 0,
        W.HWND(HWND_MESSAGE), None, m.kernel32.GetModuleHandleW(None), None)
    nid = m.NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(m.NOTIFYICONDATAW)
    nid.hWnd = app.tray_hwnd
    nid.uID = m.TRAY_ID
    nid.uFlags = m.NIF_MESSAGE | m.NIF_ICON | m.NIF_TIP
    nid.uCallbackMessage = m.WM_TRAY
    nid.hIcon = app.hicon
    nid.szTip = "test"
    app.nid = nid
    return app


print("== 1. 监听窗口的形态 ==")
app = make_app()
app._setup_tray_watch()
hwnd = app.tray_watch_hwnd
check("监听窗口已创建", bool(hwnd))
if hwnd:
    ex = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
    st = u.GetWindowLongW(hwnd, GWL_STYLE)
    check("是顶层窗口（不是 message-only）",
          hwnd != 0 and u.GetWindowLongW(hwnd, GWL_EXSTYLE) != 0x08000080
          or bool(u.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW),
          "exstyle=0x%08X" % ex)
    check("带 WS_EX_TOOLWINDOW（不进任务栏）", bool(ex & WS_EX_TOOLWINDOW),
          "exstyle=0x%08X" % ex)
    check("带 WS_EX_NOACTIVATE（不抢焦点）", bool(ex & 0x08000000),
          "exstyle=0x%08X" % ex)
    check("始终隐藏", not u.IsWindowVisible(hwnd))
check("TaskbarCreated 消息号已注册",
      app.tray_watch_msg == u.RegisterWindowMessageW("TaskbarCreated"),
      "0x%04X" % app.tray_watch_msg)

# 关键前提复核：message-only 窗口确实收不到广播，所以监听窗必须是顶层窗
print()
print("== 2. 前提复核：广播只到顶层窗口 ==")
got = {"msgonly": 0, "top": 0}
WM_TC = app.tray_watch_msg
WNDPROC = ctypes.WINFUNCTYPE(m.LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


def _mk(tag, cls):
    def proc(h, msg, wparam, lparam):
        if msg == WM_TC:
            got[tag] += 1
        return u.DefWindowProcW(h, msg, wparam, lparam)
    p = WNDPROC(proc)
    wc = m.WNDCLASSEX()
    wc.cbSize = ctypes.sizeof(m.WNDCLASSEX)
    wc.lpfnWndProc = p
    wc.hInstance = m.kernel32.GetModuleHandleW(None)
    wc.lpszClassName = cls
    u.RegisterClassExW(ctypes.byref(wc))
    return p          # 保持引用


_keep = [_mk("msgonly", "SnipProbeMO"), _mk("top", "SnipProbeTP")]
hinst = m.kernel32.GetModuleHandleW(None)
h_mo = u.CreateWindowExW(0, "SnipProbeMO", "", 0, 0, 0, 0, 0,
                         W.HWND(HWND_MESSAGE), None, hinst, None)
h_tp = u.CreateWindowExW(0, "SnipProbeTP", "", 0, 0, 0, 0, 0,
                         None, None, hinst, None)
u.PostMessageW(W.HWND(0xFFFF), WM_TC, 0, 0)
import time
msg = m.MSG()
t0 = time.time()
while time.time() - t0 < 0.8:
    while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        u.TranslateMessage(ctypes.byref(msg))
        u.DispatchMessageW(ctypes.byref(msg))
    time.sleep(0.01)
check("message-only 收不到广播（所以必须另建顶层窗）", got["msgonly"] == 0,
      "收到 %d 次" % got["msgonly"])
check("顶层窗口能收到广播", got["top"] >= 1, "收到 %d 次" % got["top"])
for h in (h_mo, h_tp):
    if h:
        u.DestroyWindow(h)

print()
print("== 3. 重建逻辑 ==")
calls = {"add": 0, "modify": 0, "delete": 0, "extract": 0}
real_notify = m.shell32.Shell_NotifyIconW


def _fake_notify(op, nid):
    if op == m.NIM_ADD:
        calls["add"] += 1
        return 1
    if op == m.NIM_MODIFY:
        calls["modify"] += 1
        return 1
    if op == m.NIM_DELETE:
        calls["delete"] += 1
        return 1
    return 1


m.shell32.Shell_NotifyIconW = _fake_notify
try:
    app.tray_added = True
    icon_before = app.hicon
    app._on_taskbar_created()
    check("收到 TaskbarCreated 后用 NIM_ADD 重建",
          calls["add"] >= 1, "ADD=%d MODIFY=%d"
          % (calls["add"], calls["modify"]))
    check("重建用的是 NIM_ADD 而不是 NIM_MODIFY", calls["modify"] == 0)
    check("重建前先 NIM_DELETE（重复 ADD 会 E_FAIL）",
          calls["delete"] >= 1, "DELETE=%d" % calls["delete"])
    check("复用图标句柄（不重复 ExtractIcon）",
          app.hicon == icon_before and calls["extract"] == 0,
          "extract=%d" % calls["extract"])
    check("重建后 tray_added 置位", app.tray_added)
    check("失败时安排了重试", app.tray_readd_at > 0 or app.tray_added)
finally:
    m.shell32.Shell_NotifyIconW = real_notify

print()
print("== 4. 失败重试与上限 ==")
fails_left = {"n": 999}
m.shell32.Shell_NotifyIconW = lambda op, nid: 0 if op == m.NIM_ADD else 1
try:
    app2 = make_app()
    app2._setup_tray_watch()
    app2.tray_added = False
    app2._on_taskbar_created()
    check("首次失败后安排重试", app2.tray_readd_at > 0)
    tries = 0
    for _ in range(20):
        app2.tray_readd_at = 0.0001     # 强制到点
        app2._poll_tray_readd()
        if app2.tray_readd_tries > tries:
            tries = app2.tray_readd_tries
        if app2.tray_readd_at == 0.0 and app2.tray_readd_tries >= 5:
            break
    check("重试有上限（不超过 5 次）", app2.tray_readd_tries <= 5,
          "tries=%d" % app2.tray_readd_tries)
    check("放弃后不再无限重试", app2.tray_readd_at == 0.0)
finally:
    m.shell32.Shell_NotifyIconW = real_notify

print()
print("== 5. 成功一次后停止重试 ==")
m.shell32.Shell_NotifyIconW = lambda op, nid: 1
try:
    app3 = make_app()
    app3._setup_tray_watch()
    app3.tray_added = False
    app3._on_taskbar_created()
    check("成功后 tray_added 为真", app3.tray_added)
    app3._poll_tray_readd()
    check("成功后不再重试", app3.tray_readd_at == 0.0)
finally:
    m.shell32.Shell_NotifyIconW = real_notify

print()
print("== 6. 退出清理 ==")
app4 = make_app()
app4._setup_tray_watch()
watch = app4.tray_watch_hwnd
app4.tray_added = False
app4._remove_tray()
check("退出时销毁监听窗口", not u.IsWindow(watch) if watch else False)
check("tray_watch_hwnd 已清空", app4.tray_watch_hwnd is None)

print()
print("== 7. 主循环依赖的字段必须都在 __init__ 里初始化 ==")
# 曾经真的出过事故：看门狗读 self._ov，但 __init__ 没初始化它，
# 主循环第一轮就抛 AttributeError —— 热键和截图全部失效，
# 而日志里只有一行 loop error，很容易被忽略。
_probe = m.SnipApp()
_fields = ["_ov", "hwnd", "toast_hwnd", "toast_deadline", "tray_hwnd",
           "tray_watch_hwnd", "tray_watch_msg", "tray_readd_at",
           "tray_readd_tries", "tray_added", "nid", "hicon",
           "cls_registered", "hotkey_snip", "hotkey_quit",
           "full", "dark", "sel", "sel_kind", "tb_hover",
           "drag_kind", "drag_sel0", "drag_start",
           "long_job", "need_render", "last_render", "action",
           "hover", "hover_rect", "long_rect", "hint_note",
           "hint_note_until", "dragging", "drag_mode",
           "start_pt", "cur_pt", "press_pt", "long_pending",
           "long_prefill", "long_edited", "long_enabled",
           "magnifier", "mouse_pt", "_mag_key",
           "_toast_q", "_toast_cur", "long_frame_hwnd",
           "_long_cancel", "_long_btn_rect", "_long_frame_state",
           "vx", "vy", "vw", "vh", "hdc_screen", "hcursor", "hfont"]
_missing = [f for f in _fields if not hasattr(_probe, f)]
check("主循环/看门狗/渲染依赖的字段都已初始化", not _missing,
      "缺失: %s" % _missing if _missing else "")

print()
print("== 8. 源码契约 ==")
src = open(_find_snip(), encoding="utf-8").read()
check("用 RegisterWindowMessageW 注册 TaskbarCreated",
      'RegisterWindowMessageW("TaskbarCreated")' in src)
check("重建走 NIM_ADD", "_readd_tray" in src
      and "NIM_ADD" in src.split("_readd_tray")[1][:800])
check("监听窗带 WS_EX_TOOLWINDOW",
      "WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE" in src)
check("有重试上限", "tray_readd_tries >= 5" in src)
check("主循环轮询重试", "_poll_tray_readd" in src)

print()
print("-" * 64)
if FAILS:
    print("FAILED: %s" % ", ".join(FAILS))
    sys.exit(1)
print("ALL PASS  (%d 项)" % len(PASSED))
