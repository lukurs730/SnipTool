# -*- coding: utf-8 -*-
"""选区界面「不会锁死电脑」的回归测试。

背景：曾经出现过「截图后画面卡住、无法操作电脑」的事故——整屏不透明图层
没被销毁，鼠标点击全被它吃掉。这套测试就是防止它复发的。

三层保险，每层都要测到：

  1. **鼠标穿透**：图层窗口处理 WM_NCHITTEST 并返回 HTTRANSPARENT。
     这是最关键的一条——即使图层泄漏，用户也能正常操作电脑。
     注意 WS_EX_TRANSPARENT 只管绘制顺序、不管命中测试，单靠它挡不住鼠标。
  2. **销毁无条件执行**：收尾函数（存图 / 写剪贴板 / 弹 toast）任何一步抛
     异常，图层都必须被 finally 清掉；销毁过程本身也不能被单个窗口的失败
     打断。
  3. **看门狗**：输入窗已消失而图层还在时，主循环必须立刻清掉。

不需要 GUI 交互、不需要已安装的 exe——直接在进程里造图层窗口验证。
CI（windows-latest，有桌面会话）可跑。

用法：python tests/offline/verify_nolock.py
"""
import ctypes
import importlib.util
import os
import sys
import time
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
u.WindowFromPoint.argtypes = [W.POINT]
u.WindowFromPoint.restype = W.HWND
u.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
u.IsWindow.argtypes = [W.HWND]
u.IsWindowVisible.argtypes = [W.HWND]
u.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
u.RegisterClassExW.argtypes = [ctypes.c_void_p]
u.DestroyWindow.argtypes = [W.HWND]
u.CreateWindowExW.restype = W.HWND
u.CreateWindowExW.argtypes = [
    W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE,
    ctypes.c_void_p]

FAILS = []
PASSED = []


def check(name, ok, detail=""):
    print("   %-44s %s%s" % (name, "PASS" if ok else "FAIL",
                             ("  " + detail) if detail else ""))
    (PASSED if ok else FAILS).append(name)


def layer_windows():
    """当前存在的 SnipToolLayer 窗口（不管可见与否）。"""
    out = []
    CB = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def cb(h, _):
        c = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(h, c, 64)
        if c.value == "SnipToolLayer":
            out.append(h)
        return True
    u.EnumWindows(CB(cb), 0)
    return out


# 测试用的输入窗：一个**普通**类，不返回 HTTRANSPARENT（模拟真实输入窗）
_TEST_INPUT_CLS = "SnipToolTestInput"
_TEST_WNDPROC = ctypes.WINFUNCTYPE(
    m.LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)(
        lambda hwnd, msg, wparam, lparam:
            u.DefWindowProcW(hwnd, msg, wparam, lparam))
_input_cls_ready = False


def make_app():
    """造一个只用于测试的 SnipApp：不需要托盘、热键、消息循环。"""
    global _input_cls_ready
    if not _input_cls_ready:
        wc = m.WNDCLASSEX()
        wc.cbSize = ctypes.sizeof(m.WNDCLASSEX)
        wc.lpfnWndProc = _TEST_WNDPROC
        wc.hInstance = m.kernel32.GetModuleHandleW(None)
        wc.lpszClassName = _TEST_INPUT_CLS
        u.RegisterClassExW(ctypes.byref(wc))
        _input_cls_ready = True

    from PIL import Image
    app = m.SnipApp()
    app.hdc_screen = u.GetDC(None)
    app.hcursor = None
    app.vw, app.vh, app.vx, app.vy = 1920, 1080, 0, 0
    app.full = Image.new("RGB", (1920, 1080), (240, 240, 245))
    app.dark = m.Image.blend(app.full, Image.new("RGB", (1920, 1080),
                                                 (0, 0, 0)), 0.45)
    app.hover_rect = None
    app.long_rect = None
    app.dragging = False
    app.drag_mode = False
    app.hint_note = None
    app.hint_note_until = 0
    app.tb_hover = None
    app.action = None
    app.long_job = None
    app.toast_hwnd = None
    app.toast_deadline = 0
    app._register_layer_class()
    app._create_window = lambda *a, **k: u.CreateWindowExW(
        8 | 0x80 | 0x80000, _TEST_INPUT_CLS, "SnipToolTestInput",
        0x80000000 | 0x10000000, 0, 0, 1920, 1080, None, None,
        m.kernel32.GetModuleHandleW(None), None)
    return app


PROBES = [(100, 100), (960, 540), (1500, 900), (400, 300), (1200, 200),
          (60, 1000), (1850, 60)]


# =============================================================== 1. 正常收尾
print("== 1. 正常收尾：图层必须全部销毁 ==")
app = make_app()
before = set(layer_windows())
app._ov_create()
app.sel = (300, 250, 750, 550)
app._ov_layout()
made = [h for h in layer_windows() if h not in before]
check("截图期间图层已建立", len(made) >= 2, "建了 %d 个" % len(made))

app.action = "cancel"
app._on_window_closed()
time.sleep(0.2)
left = [h for h in layer_windows() if h in made]
check("收尾后图层全部销毁", not left,
      "残留 %d 个" % len(left) if left else "")
check("_ov 已清空", not app._ov)


# =============================================================== 2. 异常收尾
print()
print("== 2. 异常收尾：保存图片抛异常，图层仍必须清掉 ==")
app2 = make_app()
before2 = set(layer_windows())
app2._ov_create()
app2.sel = (300, 250, 750, 550)
app2._ov_layout()
made2 = [h for h in layer_windows() if h not in before2]


def _boom(*a, **k):
    raise RuntimeError("模拟保存失败")


app2._finish_capture = _boom
app2.action = "finish"
raised = None
try:
    app2._on_window_closed()
except Exception as e:
    # 保险被破坏时异常会逃出来——这本身就是 FAIL，但不能让测试崩掉，
    # 否则后面几组检查全被跳过。
    raised = e
time.sleep(0.2)
left2 = [h for h in layer_windows() if h in made2]
check("异常后图层仍被 finally 清掉", not left2 and raised is None,
      "残留 %d 个 / 异常逃逸=%r" % (len(left2), raised)
      if (left2 or raised) else "")
check("_ov 已清空", not app2._ov)

# 销毁过程本身被单个窗口打断时，其余窗口仍要清掉
app2b = make_app()
before2b = set(layer_windows())
app2b._ov_create()
app2b.sel = (300, 250, 750, 550)
app2b._ov_layout()
made2b = [h for h in layer_windows() if h not in before2b]
real_free = m.SnipApp._ov_free_dc
calls = {"n": 0}


def _flaky_free(st):
    calls["n"] += 1
    if calls["n"] == 1:
        raise RuntimeError("模拟释放 DC 失败")
    return real_free(st)


m.SnipApp._ov_free_dc = staticmethod(_flaky_free)
try:
    app2b._ov_destroy()
finally:
    m.SnipApp._ov_free_dc = staticmethod(real_free)
time.sleep(0.2)
left2b = [h for h in layer_windows() if h in made2b]
check("单个窗口销毁失败不影响其余", not left2b,
      "残留 %d 个" % len(left2b) if left2b else "")


# =============================================================== 3. 鼠标穿透
print()
print("== 3. 鼠标穿透：图层存在时也点得到下面的窗口 ==")
app3 = make_app()
before3 = set(layer_windows())
app3._ov_create()
app3.sel = (300, 250, 750, 550)
app3._ov_layout()
made3 = [h for h in layer_windows() if h not in before3]
time.sleep(0.3)
input_hwnd = app3.hwnd

blocked = []
for (px, py) in PROBES:
    hw = u.WindowFromPoint(W.POINT(px, py))
    if hw in made3 and hw != input_hwnd:
        blocked.append((px, py))
check("图层不拦截鼠标（输入窗除外）", not blocked,
      "被挡: %s" % blocked[:3] if blocked else "")

top = u.WindowFromPoint(W.POINT(960, 540))
check("输入窗仍接收鼠标（未被图层盖住）",
      top == input_hwnd or top not in made3,
      "top=%s input=%s" % (top, input_hwnd))

# 输入窗消失（模拟销毁路径漏掉）后，图层依然不能挡鼠标
u.ShowWindow(input_hwnd, 0)
time.sleep(0.2)
blocked2 = []
for (px, py) in PROBES:
    hw = u.WindowFromPoint(W.POINT(px, py))
    if hw in made3:
        blocked2.append((px, py))
check("输入窗消失后图层仍不挡鼠标", not blocked2,
      "被挡: %s" % blocked2[:3] if blocked2 else "")

# 直接验证 WndProc 契约：任何图层窗口都必须返回 HTTRANSPARENT
bad_wproc = []
for h in made3:
    if h == input_hwnd:
        continue
    r = m._layer_wndproc(h, m.WM_NCHITTEST, 0, 0)
    if r != m.HTTRANSPARENT:
        bad_wproc.append((h, r))
check("图层 WndProc 对 WM_NCHITTEST 返回 HTTRANSPARENT", not bad_wproc,
      "异常: %s" % bad_wproc[:2] if bad_wproc else "")

app3._ov_destroy()
time.sleep(0.2)
left3 = [h for h in layer_windows() if h in made3]
check("手动销毁后无残留", not left3, "残留 %d 个" % len(left3) if left3 else "")


# =============================================================== 4. 看门狗
print()
print("== 4. 看门狗：输入窗消失而图层还在，必须立刻清掉 ==")
app4 = make_app()
before4 = set(layer_windows())
app4._ov_create()
app4.sel = (300, 250, 750, 550)
app4._ov_layout()
made4 = [h for h in layer_windows() if h not in before4]
check("图层已建立", len(made4) >= 2)

# 模拟「输入窗没了但没人收尾」：直接销毁输入窗，且不调用任何收尾函数
if app4.hwnd:
    u.DestroyWindow(app4.hwnd)
app4.hwnd = None
time.sleep(0.1)

# 跑**真实**的主循环体。它是死循环，所以用哨兵打断：图层该被看门狗清掉，
# 之后主循环会走到 _run_long_capture，我们在那里抛异常把循环停下。
# 这样测的是产品代码里的看门狗，而不是测试自己复制的逻辑——复制品在
# 保险被删掉时照样会「通过」，等于没测。
msg = m.MSG()
sentinel = {"raised": False}


def _stop_after_clear(job):
    sentinel["raised"] = True
    raise KeyboardInterrupt("watchdog pass done")


app4.long_job = object()          # 让主循环走到看门狗之后的那一段
app4._run_long_capture = _stop_after_clear
try:
    app4._loop_once(msg)
except KeyboardInterrupt:
    pass
time.sleep(0.2)
left4 = [h for h in layer_windows() if h in made4]
check("真实主循环的看门狗清掉了图层",
      sentinel["raised"] and not left4,
      "残留 %d 个 / 循环走到看门狗后=%s" % (len(left4), sentinel["raised"])
      if (left4 or not sentinel["raised"]) else "")


# =============================================================== 5. 兜底
print()
print("== 5. 进程级兜底：紧急清理不留窗口 ==")
app5 = make_app()
before5 = set(layer_windows())
app5._ov_create()
app5.sel = (300, 250, 750, 550)
app5._ov_layout()
made5 = [h for h in layer_windows() if h not in before5]
if app5.hwnd:
    u.DestroyWindow(app5.hwnd)
    app5.hwnd = None
m._emergency_clear_layers()
time.sleep(0.2)
left5 = [h for h in layer_windows() if h in made5]
check("紧急清理后无残留", not left5, "残留 %d 个" % len(left5) if left5 else "")


# =============================================================== 6. 静态契约
print()
print("== 6. 源码契约：关键保险不能被后续改动删掉 ==")
src = open(_find_snip(), encoding="utf-8").read()
check("图层 WndProc 处理 WM_NCHITTEST",
      "WM_NCHITTEST" in src and "HTTRANSPARENT" in src)
check("图层销毁在 finally 里", "finally:" in src
      and src.count("_ov_destroy()") >= 4)
check("主循环有看门狗", "watchdog" in src)
check("进程级兜底存在", "_emergency_clear_layers" in src)
check("render 异常不崩主循环",
      "render error" in src and "_loop_once" in src)


print()
print("-" * 60)
if FAILS:
    print("FAILED: %s" % ", ".join(FAILS))
    sys.exit(1)
print("ALL PASS  (%d 项)" % len(PASSED))
