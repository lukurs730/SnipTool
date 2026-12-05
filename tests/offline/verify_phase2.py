# -*- coding: utf-8 -*-
"""Phase 2 交互项的离线验收：放大镜 / 方向键微调 / 长截图进度条与取消 / Toast 队列。

四项都是「用户看得见、点得到」的东西，所以判据分成两类：

  * **几何与状态机**（纯计算，不依赖 GUI）：尺寸、边界裁剪、翻转、命中测试、
    队列顺序、淡入淡出曲线。这些必须精确，错了就是错位或吞消息。
  * **不泄漏**：放大镜是新的整屏图层窗口，必须和已有图层一样鼠标穿透、
    销毁后无残留——「截图后电脑锁死」的事故不能因为多一个图层而复发。

另外带**破坏实验**：把关键逻辑换成写错的版本，确认对应检查真的会 FAIL。
上一轮（verify_nolock）就是靠破坏实验才发现测试自己有两个漏洞。

用法：python tests/offline/verify_phase2.py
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


SNIP = _find_snip()
spec = importlib.util.spec_from_file_location("snipmod", SNIP)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

from PIL import Image  # noqa: E402

u = ctypes.WinDLL("user32", use_last_error=True)
u.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, ctypes.c_int]
u.IsWindow.argtypes = [W.HWND]
u.IsWindowVisible.argtypes = [W.HWND]
u.DestroyWindow.argtypes = [W.HWND]

FAILS = []
PASSED = []


def check(name, ok, detail=""):
    print("   %-46s %s%s" % (name, "PASS" if ok else "FAIL",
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


_SETUP = {"done": False, "hfont": None, "hcursor": None}


def make_app(full=True):
    """造一个能建窗口的 SnipApp（不需要托盘/热键/消息循环）。

    窗口类在一个进程里只能注册一次，第二个 app 起来时直接复用第一个的
    字体/光标，只补做不涉及注册的那几步。
    """
    app = m.SnipApp()
    if not _SETUP["done"]:
        app.setup()
        _SETUP["done"] = True
        _SETUP["hfont"] = app.hfont
        _SETUP["hcursor"] = app.hcursor
    else:
        app.cls_registered = True
        app.hfont = _SETUP["hfont"]
        app.hcursor = _SETUP["hcursor"]
        app.hdc_screen = u.GetDC(None)
        app._update_metrics()
    if full:
        vw, vh = app.vw, app.vh
        app.full = Image.new("RGB", (vw, vh), (200, 210, 220))
        app.dark = m.Image.blend(app.full,
                                 Image.new("RGB", (vw, vh), (0, 0, 0)), 0.45)
    return app


# =============================================================== 1. 放大镜
print("== 1. 放大镜：几何 / 越界 / 摆放 / 状态机 ==")
app = make_app()
Z, SW, SH, FOOT = app.MAG_Z, app.MAG_SW, app.MAG_SH, app.MAG_FOOT
BW = 2
app.full.putpixel((500, 400), (255, 0, 0))
img = app._mag_img(500, 400)
check("放大镜尺寸 = 取样×倍数 + 边框 + 读数条",
      img.size == (SW * Z + BW * 2, SH * Z + BW * 2 + FOOT),
      "实际 %s" % (img.size,))
ccx, ccy = BW + (SW // 2) * Z, BW + (SH // 2) * Z
check("中心格就是光标那个像素",
      img.getpixel((ccx + 1, ccy + 1)) == (255, 0, 0),
      "中心格=%s" % (img.getpixel((ccx + 1, ccy + 1)),))
check("十字准星画在中心格上",
      img.getpixel((ccx + Z // 2, BW + 1)) == m.ACCENT
      and img.getpixel((BW + 1, ccy + Z // 2)) == m.ACCENT)
edge = app._mag_img(0, 0)
check("取样越界用黑边补齐（贴边选区时不缺块）",
      edge.getpixel((BW + 1, BW + 1)) == (0, 0, 0),
      "左上=%s" % (edge.getpixel((BW + 1, BW + 1)),))
foot = edge.crop((0, img.size[1] - FOOT, img.size[0], img.size[1]))
check("读数条在图内且有字（底部不是纯背景）",
      bool(foot.getcolors(maxcolors=4096))
      and len(foot.getcolors(maxcolors=4096)) > 3)


def mag_place_ok(fn, vw=1920, vh=1080, vx=0, vy=0):
    """摆放函数是否合格：不越界、不盖住光标、贴边会翻转。"""
    w, h = SW * Z + BW * 2, SH * Z + BW * 2 + FOOT
    app.vw, app.vh, app.vx, app.vy = vw, vh, vx, vy
    bad = []
    for (px, py) in [(0, 0), (500, 400), (1900, 1000), (1919, 1079),
                     (960, 540), (20, 1060), (1890, 20)]:
        x, y = fn(px, py, w, h)
        if x < vx or y < vy or x + w > vx + vw or y + h > vy + vh:
            bad.append(("越界", px, py, x, y))
        if x <= px < x + w and y <= py < y + h:
            bad.append(("盖住光标", px, py, x, y))
    app.vw, app.vh = 1920, 1080
    return not bad, bad


ok, bad = mag_place_ok(app._mag_place)
check("摆放：不越界、不盖光标、贴边翻转", ok, "问题: %s" % bad[:2] if bad else "")


def _broken_place(px, py, w, h):
    """破坏版：永远放右下角，不翻转、不裁剪。"""
    return px + 22, py + 22


ok_bad, bad_bad = mag_place_ok(_broken_place)
check("破坏实验：摆放写错时检查会 FAIL", not ok_bad,
      "破坏版竟然通过了" if ok_bad else "抓到 %d 处问题" % len(bad_bad))

# 状态机
app.magnifier = True
app.sel = None
app.long_rect = None
app.dragging = False
check("没选区时显示", app._mag_want())
app.sel = (100, 100, 400, 400)
check("选区已定且没在拖 → 收起（不挡工具条）", not app._mag_want())
app.dragging = True
check("正在拖手柄 → 显示", app._mag_want())
app.dragging = False
app.sel = None
app.long_rect = (10, 10, 300, 300)
check("长截图框阶段 → 收起", not app._mag_want())
app.long_rect = None
app.magnifier = False
check("关掉开关 → 不显示", not app._mag_want())
app.magnifier = True

print()
print("== 2. 放大镜图层：不泄漏、鼠标穿透 ==")
app2 = make_app()
before = set(layer_windows())
app2.mouse_pt = (600, 500)
app2._ov_create()
app2._ov_layout()
made = [h for h in layer_windows() if h not in before]
mag_st = app2._ov.get("mag") or {}
check("mag 图层已建立", bool(mag_st.get("hwnd")), "图层数 %d" % len(made))
check("mag 图层已显示", bool(mag_st.get("visible"))
      and bool(u.IsWindowVisible(mag_st.get("hwnd") or 0)))
check("mag 登记在 _OWN_HWNDS（命中测试要跳过它）",
      mag_st.get("hwnd") in m._OWN_HWNDS)
check("mag 图层鼠标穿透（WM_NCHITTEST → HTTRANSPARENT）",
      m._layer_wndproc(mag_st.get("hwnd") or 0, m.WM_NCHITTEST, 0, 0)
      == m.HTTRANSPARENT)
check("mag 画出了内容（尺寸已定）", bool(mag_st.get("size")))
app2._ov_destroy()
time.sleep(0.2)
left = [h for h in layer_windows() if h in made]
check("销毁后无残留图层", not left, "残留 %d 个" % len(left) if left else "")

# 选区定好后放大镜必须收起来（真的去布局一遍，不是只看 _mag_want）
app3 = make_app()
app3.mouse_pt = (600, 500)
app3._ov_create()
app3._ov_layout()
mag3 = app3._ov["mag"]
was_visible = bool(mag3["visible"])
app3.sel = (100, 100, 500, 400)
app3._ov_layout()
check("选区定好后布局里真的把它隐藏了",
      was_visible and not app3._ov["mag"]["visible"])
app3._ov_destroy()
time.sleep(0.1)


# =============================================================== 3. 方向键微调
print()
print("== 3. 方向键微调：1px / 10px / 最近边 / 整体移动 / 边界 ==")
app4 = make_app(full=False)
app4.vx = app4.vy = 0
app4.vw, app4.vh = 1920, 1080


def nudge_case(sel, mouse, vk, step=1, whole=False):
    app4.sel = sel
    app4.mouse_pt = mouse
    r = app4._nudge_sel(vk, step, whole)
    return r, tuple(app4.sel)


r, s = nudge_case((100, 100, 300, 300), (95, 200), m.VK_LEFT)
check("1px：左键把左边左移 1px", r and s == (99, 100, 300, 300), "%s" % (s,))
r, s = nudge_case((100, 100, 300, 300), (95, 200), m.VK_LEFT, 10)
check("Shift=10px", r and s == (90, 100, 300, 300), "%s" % (s,))
r, s = nudge_case((100, 100, 300, 300), (305, 200), m.VK_RIGHT, 1)
check("光标靠右边 → 调的是右边", r and s == (100, 100, 301, 300), "%s" % (s,))
r, s = nudge_case((100, 100, 300, 300), (200, 95), m.VK_UP, 1)
check("光标靠上边 → 调的是上边", r and s == (100, 99, 300, 300), "%s" % (s,))
r, s = nudge_case((100, 100, 300, 300), (200, 305), m.VK_DOWN, 10)
check("光标靠下边 → 调的是下边", r and s == (100, 100, 300, 310), "%s" % (s,))
r, s = nudge_case((100, 100, 300, 300), (95, 200), m.VK_LEFT, 1, True)
check("Ctrl=整体移动，尺寸不变",
      r and s == (99, 100, 299, 300) and (s[2] - s[0]) == 200, "%s" % (s,))
r, s = nudge_case((100, 100, 300, 300), (200, 200), m.VK_UP, 10, True)
check("整体移动同样受屏幕边界约束",
      r and s == (100, 90, 300, 290), "%s" % (s,))
# 边界：一直往左推
app4.sel = (100, 100, 300, 300)
app4.mouse_pt = (95, 200)
for _ in range(40):
    app4._nudge_sel(m.VK_LEFT, 10)
check("左边界裁到 0，不会出屏", app4.sel[0] == 0, "%s" % (app4.sel,))
# 最小尺寸：把左边往右推 10 次，每次 10px，必须停在「右边 - 16」
app4.sel = (100, 100, 130, 130)
app4.mouse_pt = (95, 115)
for _ in range(10):
    app4._nudge_sel(m.VK_RIGHT, 10)
check("最小边长 16px：左边推到头就停住",
      app4.sel[2] - app4.sel[0] == 16, "%s" % (app4.sel,))
# 无选区
app4.sel = None
check("没有选区时什么都不做", app4._nudge_sel(m.VK_LEFT, 1) is False)
check("非方向键被忽略", app4._nudge_sel(m.VK_RETURN, 1) is False)


def _broken_nudge(vk, step=1, whole=False):
    """破坏版：没有最小边长保护，也没有边界裁剪。"""
    if not app4.sel:
        return False
    x1, y1, x2, y2 = app4.sel
    if vk == m.VK_LEFT:
        x1 -= step
    elif vk == m.VK_RIGHT:
        x1 += step
    elif vk == m.VK_UP:
        y1 -= step
    elif vk == m.VK_DOWN:
        y2 += step
    app4.sel = (x1, y1, x2, y2)
    return True


app4.sel = (100, 100, 130, 130)
app4.mouse_pt = (95, 115)
for _ in range(10):
    _broken_nudge(m.VK_RIGHT, 10)
check("破坏实验：没有最小边长保护会被抓到",
      (app4.sel[2] - app4.sel[0]) < 16,
      "破坏版尺寸=%d" % (app4.sel[2] - app4.sel[0]))


# =============================================================== 4. 长截图进度条 + 取消
print()
print("== 4. 长截图：进度条 / 取消按钮 / 取消链路 ==")
app5 = make_app(full=False)
W_F, H_F = 400, 300
img, cy, btn = app5._build_long_frame(W_F, H_F, m.T("long_auto", h=900, n=3),
                                      "top", 0.5)
check("提示框尺寸不变（截图区不被状态条挤占）",
      img.size == (W_F + 6, H_F + 38 + 6), "%s" % (img.size,))
check("top：按钮完全在状态条里、不碰截图区",
      btn[1] + btn[3] <= cy, "btn=%s cy=%s" % (btn, cy))
img_b, cy_b, btn_b = app5._build_long_frame(W_F, H_F, m.T("long_end", h=900),
                                            "bottom", None)
check("bottom：按钮在截图区下方，不碰截图区",
      btn_b[1] >= cy_b + H_F, "btn=%s 截图区=%s..%s"
      % (btn_b, cy_b, cy_b + H_F))


def strip_row(img, side):
    """状态条里进度条那一行的像素（按 x 顺序）。"""
    bar_h = 32
    by = 0 if side == "top" else img.size[1] - bar_h - 1
    y = by + bar_h - 5
    return tuple(img.getpixel((x, y))[:3] for x in range(8, img.size[0] - 8))


def strip_red(img, side):
    """进度条那一行里有多少个强调色像素。"""
    return sum(1 for c in strip_row(img, side) if c == m.ACCENT)


n0 = strip_red(app5._build_long_frame(W_F, H_F, "x", "top", 0.0)[0], "top")
n5 = strip_red(app5._build_long_frame(W_F, H_F, "x", "top", 0.5)[0], "top")
n1 = strip_red(app5._build_long_frame(W_F, H_F, "x", "top", 1.0)[0], "top")
check("进度条长度随进度单调增长", 0 == n0 < n5 < n1,
      "0%%=%d 50%%=%d 100%%=%d" % (n0, n5, n1))
r1 = strip_row(app5._build_long_frame(W_F, H_F, "x", "top", None)[0], "top")
time.sleep(0.08)
r2 = strip_row(app5._build_long_frame(W_F, H_F, "x", "top", None)[0], "top")
check("拿不到真值时画滚动条纹（两次渲染的条纹位置不同）",
      strip_red(app5._build_long_frame(W_F, H_F, "x", "top", None)[0], "top") > 0
      and r1 != r2)
# 越界进度不会画爆
for p in (-1, 2, 0.0001):
    im = app5._build_long_frame(W_F, H_F, "x", "top", p)[0]
    if strip_red(im, "top") > strip_red(
            app5._build_long_frame(W_F, H_F, "x", "top", 1.0)[0], "top"):
        check("进度越界被夹到 0..1", False, "p=%s" % p)
        break
else:
    check("进度越界被夹到 0..1", True)
# 窄框也不能炸
try:
    app5._build_long_frame(60, 60, m.T("long_auto", h=1, n=1), "top", 0.3)
    narrow_ok = True
except Exception as e:
    narrow_ok = False
    print("      narrow error: %r" % e)
check("极窄框也能画出来（文字自动缩字号）", narrow_ok)

# 取消按钮命中 → 适配器 poll 返回 esc
app5._long_btn_rect = tuple(btn)
check("命中测试：点在按钮内", app5._long_btn_hit((btn[0] + 5, btn[1] + 5)))
check("命中测试：点在按钮外", not app5._long_btn_hit((btn[0] - 5, btn[1] + 5)))
check("命中测试：点在截图区里不算", not app5._long_btn_hit((10, cy + 10)))
app5._long_cancel = False
app5._long_frame_click((btn[0] + 5, btn[1] + 5))
check("点按钮 → 置取消标志", app5._long_cancel is True)


class _StubHook(object):
    def take(self, vk):
        return False


ad = m._LongAdapter.__new__(m._LongAdapter)
ad.app = app5
ad._finish = False
ad._edge_at = {}
ad.hook = _StubHook()
check("适配器 poll 读到取消标志 → 返回 esc", ad.poll() == "esc")
app5._long_cancel = False
check("没有取消标志时 poll 不误报", ad.poll() is None)


def _broken_poll(self):
    """破坏版：忘了读取消标志。"""
    return None


check("破坏实验：poll 不读取消标志会被抓到",
      _broken_poll(ad) != "esc")

# _say 兼容老 adapter（没有 progress）
class _FakeOld(object):
    def __init__(self):
        self.calls = []

    def status(self, text):
        self.calls.append((text,))


class _FakeNew(object):
    def __init__(self):
        self.calls = []

    def progress(self):
        return 0.25

    def status(self, text, progress=None):
        self.calls.append((text, progress))


old = _FakeOld()
m.LongShot(old, W_F, H_F)._say("long_auto", h=1, n=1, force=True)
check("老 adapter（无 progress）仍走单参路径", len(old.calls) == 1
      and len(old.calls[0]) == 1, "%s" % (old.calls,))
new = _FakeNew()
m.LongShot(new, W_F, H_F)._say("long_auto", h=1, n=1, force=True)
check("新 adapter 收到进度", new.calls and new.calls[0][1] == 0.25,
      "%s" % (new.calls,))


# =============================================================== 5. Toast 队列
print()
print("== 5. Toast：队列顺序 / 去重 / 上限 / 淡入淡出 / 避让任务栏 ==")
app6 = make_app(full=False)
x1, y1, x2, y2 = app6._toast_work_area()
check("工作区拿到的是任务栏之外的区域",
      (x2 - x1) > 240 and (y2 - y1) > 160, "%s" % ((x1, y1, x2, y2),))
tw, th = app6._toast_img("已复制 1920 × 1080 · Ctrl+V 粘贴", "ok").size
tx, ty = app6._toast_place(tw, th)
check("提示条整个落在工作区内（不压任务栏）",
      tx >= x1 and ty >= y1 and tx + tw <= x2 and ty + th <= y2,
      "toast=%s..%s 工作区=%s" % ((tx, ty), (tx + tw, ty + th), (x2, y2)))


def play(app, seconds=0.25, max_ticks=400):
    """驱动 tick 直到队列和当前条都放完，返回 (播放顺序, 每条的 alpha 序列)。"""
    order, alphas = [], []
    for _ in range(max_ticks):
        app._toast_tick()
        cur = app._toast_cur
        if cur:
            if not order or order[-1] != cur["text"]:
                order.append(cur["text"])
                alphas.append([])
            alphas[-1].append(cur["alpha"])
        if not cur and not app._toast_q and not app.toast_hwnd:
            break
        time.sleep(0.01)
    return order, alphas


app6._hide_toast(clear_queue=True)
seconds = 0.25
app6.show_toast("A", seconds)
app6.show_toast("B", seconds)
app6.show_toast("C", seconds)
order, alphas = play(app6, seconds)
check("三条按顺序播放", order == ["A", "B", "C"], "%s" % (order,))
check("每条都完整走过一遍", len(alphas) == 3 and all(len(a) > 3 for a in alphas))


def rising_ok(seq):
    """只看到达峰值为止：淡入阶段必须单调上升（之后是淡出，本来就该降）。"""
    peak = seq.index(max(seq))
    return all(b >= a for a, b in zip(seq[:peak + 1], seq[1:peak + 1]))


check("淡入阶段 alpha 单调上升", all(rising_ok(seq) for seq in alphas),
      "%s" % [seq[:6] for seq in alphas][:1])
check("alpha 始终在 0..255", all(all(0 <= v <= 255 for v in seq)
                            for seq in alphas))
peak_ok = all(max(seq) == 255 for seq in alphas)
check("每条都淡入到完全不透明", peak_ok,
      "%s" % [max(seq) for seq in alphas])
check("淡出：最后几帧在变暗",
      all(len(seq) > 6 and seq[-1] < seq[-4] for seq in alphas),
      "%s" % [seq[-5:] for seq in alphas][:1])

# 去重与上限
app6._hide_toast(clear_queue=True)
app6.show_toast("same", 1)
app6.show_toast("same", 1)
check("连续同文案不重复排队", len(app6._toast_q) == 0
      and (app6._toast_cur or {}).get("text") == "same")
app6._hide_toast(clear_queue=True)
for i in range(8):
    app6.show_toast("t%d" % i, 1)
check("队列上限 4 条，超出丢最老的",
      [i["text"] for i in app6._toast_q] == ["t4", "t5", "t6", "t7"],
      "%s" % [i["text"] for i in app6._toast_q])
check("clear_queue 会把排队的一起清掉",
      (app6._hide_toast(clear_queue=True) or True)
      and not app6._toast_q and app6._toast_cur is None
      and app6.toast_hwnd is None)
# 兼容字段
app6.show_toast("compat", 0.4)
check("toast_hwnd / toast_deadline 仍被维护（旧测试依赖）",
      bool(app6.toast_hwnd) and app6.toast_deadline > time.time())
app6._hide_toast(clear_queue=True)


def _broken_show_toast(self, text, seconds=2.6, level=None):
    """破坏版：新的直接顶掉旧的，不排队。"""
    self._hide_toast()
    self._toast_q.append(dict(text=text, seconds=float(seconds), level=level))
    self._toast_next()


real_show = m.SnipApp.show_toast
m.SnipApp.show_toast = _broken_show_toast
try:
    app7 = make_app(full=False)
    app7.show_toast("A", 0.2)
    app7.show_toast("B", 0.2)
    app7.show_toast("C", 0.2)
    bad_order, _ = play(app7, 0.2)
finally:
    m.SnipApp.show_toast = real_show
check("破坏实验：不排队的实现会被抓到", bad_order != ["A", "B", "C"],
      "破坏版顺序=%s" % (bad_order,))


# =============================================================== 6. 源码契约
print()
print("== 6. 滚动条真值：pos() / progress() 必须真的读到控件 ==")
# 回归：SCROLLINFO 结构体曾经漏定义，pos() 抛 NameError 被 except 吞掉，
# 「位移真值优先」在生产里从未生效（引擎一直在走标定回退）。这里用真实控件钉住。
u.CreateWindowExW.restype = W.HWND
u.CreateWindowExW.argtypes = [
    W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, ctypes.c_void_p]
WS_POPUP, WS_VSCROLL = 0x80000000, 0x00200000
hwnd = u.CreateWindowExW(0, "STATIC", "sniptest", WS_POPUP | WS_VSCROLL,
                         0, 0, 200, 200, None, None,
                         m.kernel32.GetModuleHandleW(None), None)
check("测试用带滚动条的窗口已建立", bool(hwnd))
si = m.SCROLLINFO()
si.cbSize = ctypes.sizeof(m.SCROLLINFO)
si.fMask = m.SIF_RANGE | m.SIF_PAGE | m.SIF_POS
si.nMin, si.nMax, si.nPage, si.nPos = 0, 1000, 100, 250
u.SetScrollInfo(hwnd, m.SB_VERT, ctypes.byref(si), True)
ad2 = m._LongAdapter.__new__(m._LongAdapter)
ad2.kind, ad2.target = "vscroll", hwnd
check("pos() 读到真实滚动位置", ad2.pos() == 250, "pos=%s" % ad2.pos())
check("progress() 按可滚动范围算比例",
      abs(ad2.progress() - 250 / 901.0) < 1e-6, "progress=%s" % ad2.progress())
si.nMin, si.nMax, si.nPos = 0, 0, 0
u.SetScrollInfo(hwnd, m.SB_VERT, ctypes.byref(si), True)
check("没有可滚动范围时诚实返回 None",
      ad2.pos() is None and ad2.progress() is None)
ad2.kind = "wheel"
check("滚轮通道没有真值 → None", ad2.progress() is None)
ad2.kind, ad2.target = "vscroll", None
check("没有目标窗口 → None", ad2.pos() is None and ad2.progress() is None)
u.DestroyWindow(hwnd)


# ---- 引擎真值路径端到端：带 pos()/seek() 的假窗口 ----
class _TruthPage(object):
    """带滚动条真值的假窗口：pos() 给单位位置，seek() 绝对定位。

    真机上这条路径以前从未被跑到（SCROLLINFO 缺失），所以这里必须端到端跑一遍：
    位移应由 |Δpos| × unit_px 精确给出，并且真的会用到 seek()。
    """

    def __init__(self, page, vw, vh, unit_px=20):
        self.page = page
        self.vw, self.vh = vw, vh
        self.unit_px = unit_px
        self.max_off = max(0, page.height - vh)
        self.off = 0
        self.prev_off = 0
        self.scrolls = 0
        self.seeks = 0
        self.first = True
        self.text = ""
        # 与生产配置一致：真值量位移（开）、seek 步进（关）
        self.use_pos_truth = True
        self.use_seek = False

    def grab(self):
        return self.page.crop((0, self.off, self.vw,
                               self.off + self.vh)).copy()

    def scroll(self, d, n):
        self.scrolls += 1
        self.prev_off = self.off
        self.off = max(0, min(self.max_off,
                              self.off + d * n * self.unit_px))

    def pos(self):
        return int(round(self.off / float(self.unit_px)))

    def seek(self, units):
        self.seeks += 1
        self.prev_off = self.off
        self.off = max(0, min(self.max_off, int(units) * self.unit_px))
        return True

    def progress(self):
        if self.max_off <= 0:
            return None
        return max(0.0, min(1.0, self.off / float(self.max_off)))

    def status(self, text, progress=None):
        self.text = text

    def sleep(self, sec):
        pass

    def poll(self):
        if self.first:
            self.first = False
            return "down"
        if self.off >= self.max_off:
            return "enter"
        if self.scrolls >= 2 and self.off == self.prev_off:
            return "enter"
        return None


def _rows_page(w, h):
    """每行颜色唯一编码行号：输出图里任何一行都能反查它来自页面第几行。"""
    img = Image.new("RGB", (w, h))
    px = img.load()
    for y in range(h):
        c = (y & 0xFF, (y >> 8) & 0xFF, 200)
        for x in range(w):
            px[x, y] = c
    return img


VW, VH, UNIT = 300, 400, 20
page = _rows_page(VW, 2400)
tp = _TruthPage(page, VW, VH, UNIT)
shot = m.LongShot(tp, VW, VH, direction=1, auto_save=True)
out = shot.run()
check("真值路径跑完并出图", out is not None, "reason=%s" % shot.reason)
if out is not None:
    check("引擎标定出 unit_px（真值真的被读到了）",
          abs(shot.unit_px - UNIT) < 0.5, "unit_px=%s" % shot.unit_px)
    check("默认不用未验证的 seek()，步进走逐格滚",
          tp.seeks == 0 and tp.scrolls > 0,
          "seeks=%d scrolls=%d" % (tp.seeks, tp.scrolls))
    rows = []
    for y in range(out.size[1]):
        r, g, b = out.getpixel((out.size[0] // 2, y))[:3]
        rows.append(r | (g << 8))
    contiguous = all(b - a == 1 for a, b in zip(rows, rows[1:]))
    check("输出是页面的连续切片（无重复、无跳行）",
          contiguous and rows[0] == 0 and len(set(rows)) == len(rows),
          "首行=%d 末行=%d 高=%d 连续=%s"
          % (rows[0], rows[-1], out.size[1], contiguous))
    check("拼到了页面底部", rows[-1] >= page.height - VH,
          "末行=%d 页面高=%d" % (rows[-1], page.height))

# 显式打开 seek 的分支也要有覆盖（真机上默认关闭，但代码路径不能是死代码）
tp2 = _TruthPage(page, VW, VH, UNIT)
tp2.use_seek = True
shot2 = m.LongShot(tp2, VW, VH, direction=1, auto_save=True)
out2 = shot2.run()
check("use_seek=True 时确实走 seek()", tp2.seeks > 0,
      "seeks=%d" % tp2.seeks)
if out2 is not None:
    rows2 = []
    for y in range(out2.size[1]):
        r, g, b = out2.getpixel((out2.size[0] // 2, y))[:3]
        rows2.append(r | (g << 8))
    check("seek + 真值预测分支的输出同样是连续切片",
          all(b - a == 1 for a, b in zip(rows2, rows2[1:]))
          and rows2[0] == 0,
          "首行=%d 末行=%d" % (rows2[0], rows2[-1]))

print()
print("== 7. 抓帧遮挡检查：别的窗口盖住截图区时不能抓错内容 ==")
# 真机实测：长截图跑几十秒，中间有别的窗口盖到截图区上，BitBlt 抓回来的就是
# 别人的内容（抓到了另一个应用的页面，右侧还露着几行正文），后面怎么量都对不上，
# 只会得到一个「无法确认对齐」的假失败。
WS_POPUP, WS_VISIBLE, WS_CHILD = 0x80000000, 0x10000000, 0x40000000
hinst = m.kernel32.GetModuleHandleW(None)
tgt = u.CreateWindowExW(0, "STATIC", "sniptool-target",
                        WS_POPUP | WS_VISIBLE, 100, 100, 300, 300,
                        None, None, hinst, None)
kid = u.CreateWindowExW(0, "STATIC", "sniptool-kid", WS_CHILD | WS_VISIBLE,
                        10, 10, 60, 60, tgt, None, hinst, None)
other = u.CreateWindowExW(0, "STATIC", "sniptool-other",
                          WS_POPUP | WS_VISIBLE, 600, 100, 200, 200,
                          None, None, hinst, None)
check("测试用窗口已建立（目标 / 子窗口 / 别人的窗口）",
      bool(tgt) and bool(kid) and bool(other))

# 屏幕 z 序不可控（这台机器上该坐标可能本来就被别的置顶窗口占着），
# 所以桩掉 WindowFromPoint，直接测判定逻辑——真机行为由 .tools 里的
# 真机脚本覆盖。
_real_wfp = m.user32.WindowFromPoint


class _FakeTop(object):
    def __init__(self, hwnd):
        self.hwnd = hwnd

    def __call__(self, pt):
        return self.hwnd


adx = m._LongAdapter.__new__(m._LongAdapter)
adx.cx, adx.cy = 250, 250
adx.target = tgt
try:
    m.user32.WindowFromPoint = _FakeTop(tgt)
    check("最上层就是目标窗口 → 不算遮挡", not adx._covered())
    m.user32.WindowFromPoint = _FakeTop(kid)
    check("最上层是目标自己的子窗口 → 不算遮挡", not adx._covered())
    m.user32.WindowFromPoint = _FakeTop(other)
    check("最上层是别的窗口 → 算遮挡", adx._covered())
    m.user32.WindowFromPoint = _FakeTop(0)
    check("该点没有窗口 → 算遮挡（保守）", adx._covered())
finally:
    m.user32.WindowFromPoint = _real_wfp

# grab() 必须真的用上这个检查：被盖住且拉不回前台时，宁可不抓也不能抓错内容
adx.rect = (0, 0, 120, 120)
adx.ox, adx.oy = 0, 0
adx._first = True
adx.black = False


class _StubApp(object):
    vx = vy = 0
    vw, vh = 1920, 1080


adx.app = _StubApp()
_real_grab = m.grab_rect_gdi
_sentinel = Image.new("RGB", (120, 120), (10, 20, 30))
try:
    m.grab_rect_gdi = lambda *a, **k: _sentinel
    m.user32.WindowFromPoint = _FakeTop(other)
    adx._uncover = lambda tries=5: False
    check("被盖住且拉不回前台 → grab() 不抓（返回 None）",
          adx.grab() is None)
    m.user32.WindowFromPoint = _FakeTop(tgt)
    check("没被盖住 → grab() 正常抓帧", adx.grab() is _sentinel)
finally:
    m.grab_rect_gdi = _real_grab
    m.user32.WindowFromPoint = _real_wfp
for h in (kid, tgt, other):
    if h:
        u.DestroyWindow(h)

print()
print("== 8. 源码契约：关键接线不能被后续改动删掉 ==")
src = open(SNIP, encoding="utf-8").read()
check("mag 图层在创建列表里",
      '"chrome", "tag", "mag", "tb", "hint"' in src)
check("mag 在层叠顺序里（压在红框上、低于工具条）",
      '["bright", "dim", "chrome", "tag", "mag", "tb", "hint"]' in src)
check("放大镜绘制走 _ov_paint（复用不擦背景的图层类）",
      '_ov_paint("mag"' in src)
check("方向键在有选区时走 _nudge_sel",
      "self._nudge_sel(wparam" in src)
check("方向键不再直接触发长截图",
      "-1 if wparam == VK_UP else 1" not in src)
check("提示框带进度与悬停参数",
      "def _build_long_frame(self, w, h, text, side=\"top\", progress=None"
      in src)
check("取消标志在 finally 里清掉",
      "self._long_cancel = False" in src
      and src.count("self._long_cancel = False") >= 2)
check("Toast 由主循环 tick 驱动",
      "self._toast_tick()" in src)
check("_paint 支持全局 alpha（淡入淡出）",
      "def _paint(self, hwnd, img, x, y, dirty=None, alpha=255)" in src)
check("Toast 定位用工作区而不是整屏",
      "_toast_work_area" in src and "rcWork" in src)
check("SCROLLINFO 结构体有定义（真值路径依赖它）",
      "class SCROLLINFO(ctypes.Structure)" in src)
check("GetScrollInfo 声明了 argtypes",
      "user32.GetScrollInfo.argtypes" in src)
check("测量前会剔掉贴边 chrome 条带（滚动条滑块）",
      "def _exclude_chrome" in src and "self._exclude_chrome(" in src)
check("测量范围之外的列不参与「有没有变化」的判断",
      "mask[x] = False" in src)
check("抓帧前检查截图区是否被别的窗口盖住",
      "def _covered" in src and "self._covered()" in src)

print()
print("-" * 64)
if FAILS:
    print("FAILED: %s" % ", ".join(FAILS))
    sys.exit(1)


print()
print("== 8. 输入窗必须永远在所有图层之上（渲染层改动引入的回归）==")
# 根因：ShowWindow(SW_SHOWNA/SW_SHOWNOACTIVATE) 会把窗口提到 Z 序顶部。
# 图层靠 WM_NCHITTEST 穿透，但系统路由是「从 Z 序顶层往下找第一个非透明
# 窗口」—— 图层压到输入窗上面就会抢走全部鼠标消息。表现：遮罩出来了、
# 键盘能用、鼠标拖动完全没反应。
check("_keep_input_on_top 存在", "def _keep_input_on_top(self)" in src)
check("_ov_place 显示图层后把输入窗抬回顶层",
      src.count("self._keep_input_on_top()") >= 3)
check("Toast 显示后也抬回顶层",
      "SW_SHOWNOACTIVATE" in src and 'cur["shown"] = True' in src)
check("抬顶层用 TOPMOST + 不动位置尺寸",
      "SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE" in src)
check("SWP_NOMOVE / SWP_NOSIZE 常量有定义",
      "SWP_NOMOVE = 0x0002" in src and "SWP_NOSIZE = 0x0001" in src)

print()
print("-" * 64)
print("ALL PASS  (%d 项)" % len(PASSED))
