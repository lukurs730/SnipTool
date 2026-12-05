# -*- coding: utf-8 -*-
"""Phase 3 离线验收：设置窗口 DPI 适配 + 深色模式（主题化配色）。

两项都**不能只靠真机看**：
  * DPI：本机是 96，125%/150% 没法实测（改系统显示设置太侵入），
    所以布局做成纯函数 `settings_layout(dpi, work_w, work_h)`，按 dpi 精确验证；
    真机预览用 `open_settings(dpi=144)` 强制渲染（物理像素几何与 150% 用户一致）。
  * 主题：两套调色板要有可量化的判据（对比度），而不是「看起来还行」。

判据：
  1. 布局：所有控件落在客户区内、互不重叠、对话框放得进工作区、随 dpi 单调放大；
     窄屏 + 高 dpi 时必须收窄而不是跑到屏幕外。
  2. 主题：light/dark 键集合一致；文字与底色对比度达标；两套主题画出来的图确实不同；
     配置项 theme=auto|light|dark 生效，写坏的值退回 auto。

关键判据带**破坏实验**：换成写错的实现，确认对应检查真的会 FAIL。

用法：python tests/offline/verify_phase3.py
"""
import importlib.util
import json
import os
import sys
import tempfile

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

FAILS = []
PASSED = []


def check(name, ok, detail=""):
    print("   %-48s %s%s" % (name, "PASS" if ok else "FAIL",
                             ("  " + detail) if detail else ""))
    (PASSED if ok else FAILS).append(name)


def rects_overlap(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw <= bx or bx + bw <= ax or ay + ah <= by or by + bh <= ay)


def luminance(c):
    def f(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = c[:3]
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a, b):
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# =============================================================== 1. 布局
print("== 1. 设置窗口布局：按 DPI 缩放 / 不越界 / 不重叠 / 放得进工作区 ==")
WORK = (1920, 1040)
# 说明：长截图/主题的两行长说明已并进开关标题，不再单独占控件
# （设置窗口原来太冗长：3 个开关各带一行长说明 + 热键还有一行提示）。
all_ids = [m.IDC_LBL_DIR, m.IDC_PATH, m.IDC_BROWSE, m.IDC_LBL_HK, m.IDC_HOTKEY,
           m.IDC_HINT, m.IDC_LONG, m.IDC_THEME,
           m.IDC_DIAG, m.IDC_DIAG_EXPORT, m.IDC_DIAG_HINT,
           m.IDC_OK, m.IDC_CANCEL]
removed_ids = [m.IDC_LONG_HINT, m.IDC_THEME_HINT]

sizes = {}
for dpi in (96, 120, 144, 192):
    cw, ch, rects = m.settings_layout(dpi, WORK[0], WORK[1])
    sizes[dpi] = (cw, ch)
    check("dpi=%d：控件齐全（含新增的主题开关）" % dpi,
          all(i in rects for i in all_ids), "缺: %s"
          % [i for i in all_ids if i not in rects])
    check("dpi=%d：冗长的说明行已移除" % dpi,
          all(i not in rects for i in removed_ids),
          "还在: %s" % [i for i in removed_ids if i in rects])
    outside = [(i, v) for i, v in rects.items()
               if v[0] < 0 or v[1] < 0 or v[0] + v[2] > cw or v[1] + v[3] > ch]
    check("dpi=%d：所有控件都在客户区内" % dpi, not outside,
          "越界: %s" % outside[:2] if outside else "")
    ids = list(rects)
    overlaps = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1:]
                if rects_overlap(rects[a], rects[b])]
    check("dpi=%d：控件互不重叠" % dpi, not overlaps,
          "重叠: %s" % overlaps[:2] if overlaps else "")
    check("dpi=%d：对话框放得进工作区" % dpi,
          cw <= WORK[0] - 16 and ch <= WORK[1] - 16,
          "cw=%d ch=%d 工作区=%s" % (cw, ch, WORK))
    px, py, pw, ph = rects[m.IDC_PATH]
    bx, by, bw, bh = rects[m.IDC_BROWSE]
    check("dpi=%d：路径框与「浏览…」同一行且不重叠" % dpi,
          py == by and bx >= px + pw, "path=%s browse=%s"
          % (rects[m.IDC_PATH], rects[m.IDC_BROWSE]))
    ox, oy, ow, oh = rects[m.IDC_OK]
    cx, cy, cw2, ch2 = rects[m.IDC_CANCEL]
    check("dpi=%d：确定/取消在底部且不重叠" % dpi,
          oy == cy and ox + ow <= cx and oy + oh <= ch,
          "ok=%s cancel=%s ch=%d" % (rects[m.IDC_OK], rects[m.IDC_CANCEL], ch))

check("尺寸随 DPI 单调放大",
      sizes[96][0] < sizes[120][0] < sizes[144][0] < sizes[192][0]
      and sizes[96][1] < sizes[144][1] < sizes[192][1],
      "%s" % (sizes,))

# 窄屏 + 高 DPI：必须收窄/收高，而不是跑到屏幕外
SMALL = (1024, 600)
cw, ch, rects = m.settings_layout(144, SMALL[0], SMALL[1])
check("窄屏 1024×600 @144dpi：仍然放得进去",
      cw <= SMALL[0] - 16 and ch <= SMALL[1] - 16,
      "cw=%d ch=%d" % (cw, ch))
outside = [(i, v) for i, v in rects.items()
           if v[0] < 0 or v[1] < 0 or v[0] + v[2] > cw or v[1] + v[3] > ch]
check("窄屏 @144dpi：收窄后控件仍都在客户区内", not outside,
      "越界: %s" % outside[:2] if outside else "")
check("窄屏下路径框仍留有可用宽度（不塌成一条缝）",
      rects[m.IDC_PATH][2] >= 100, "path_w=%d" % rects[m.IDC_PATH][2])


def _broken_layout(dpi=96, work_w=1920, work_h=1040):
    """破坏版：完全不缩放（等于永远按 96dpi 画）。"""
    return m.settings_layout(96, work_w, work_h)


b_cw, b_ch, b_rects = _broken_layout(192, 1920, 1040)
check("破坏实验：不缩放的实现在 192dpi 下控件会比客户区小一截",
      b_cw < sizes[192][0] and b_rects[m.IDC_OK][2] < 176,
      "broken cw=%d vs %d" % (b_cw, sizes[192][0]))


# =============================================================== 2. 主题
print()
print("== 2. 主题：调色板 / 对比度 / 解析 / 绘制 ==")
check("light 与 dark 的键集合一致",
      set(m.THEMES["light"]) == set(m.THEMES["dark"]),
      "差: %s" % (set(m.THEMES["light"]) ^ set(m.THEMES["dark"]),))
check("两套调色板确实不同（不是同一份复制）",
      m.THEMES["light"]["chrome_bg"] != m.THEMES["dark"]["chrome_bg"])

for name in ("light", "dark"):
    pal = m.THEMES[name]
    c_text = contrast(pal["chrome_text"], pal["chrome_bg"])
    check("%s：正文与底色对比度 ≥ 4.5" % name, c_text >= 4.5,
          "%.2f" % c_text)
    c_btn = contrast((255, 255, 255), pal["btn_accent"])
    check("%s：强调按钮白字对比度 ≥ 3.0" % name, c_btn >= 3.0, "%.2f" % c_btn)
    c_bar = contrast(pal["bar_text"], pal["bar_bg"])
    check("%s：长截图状态条文字对比度 ≥ 4.5" % name, c_bar >= 4.5,
          "%.2f" % c_bar)
    c_cancel = contrast((255, 255, 255), pal["cancel_bg"])
    check("%s：「取消」按钮白字对比度 ≥ 3.0" % name, c_cancel >= 3.0,
          "%.2f" % c_cancel)

# 解析：配置优先，写坏退回 auto（跟随系统）
real_sys = m.system_dark_mode
try:
    m.system_dark_mode = lambda: True
    check("auto + 系统深色 → dark", m.resolve_theme({"theme": "auto"}) == "dark")
    check("auto + 系统深色 + 无配置 → dark", m.resolve_theme({}) == "dark")
    m.system_dark_mode = lambda: False
    check("auto + 系统浅色 → light", m.resolve_theme({"theme": "auto"}) == "light")
    check("显式 dark 不受系统影响", m.resolve_theme({"theme": "dark"}) == "dark")
    check("显式 light 不受系统影响", m.resolve_theme({"theme": "light"}) == "light")
    check("写坏的值退回 auto", m.resolve_theme({"theme": "彩虹"}) == "light")
    check("theme 不是字符串也不炸", m.resolve_theme({"theme": 3}) == "light")
finally:
    m.system_dark_mode = real_sys


def _broken_resolve(cfg=None):
    """破坏版：无视配置，永远跟随系统。"""
    return "dark" if m.system_dark_mode() else "light"


m.system_dark_mode = lambda: False
try:
    check("破坏实验：无视配置的解析器会被抓到",
          _broken_resolve({"theme": "dark"}) != m.resolve_theme({"theme": "dark"}))
finally:
    m.system_dark_mode = real_sys

# 配置读写
old_cfg_path = m.CONFIG_PATH
try:
    tmp = os.path.join(tempfile.gettempdir(), "sniptool_phase3_cfg.json")
    m.CONFIG_PATH = tmp
    if os.path.exists(tmp):
        os.remove(tmp)
    check("没有配置文件时 theme 默认 auto",
          m.load_config().get("theme") == "auto")
    for val, want in (("dark", "dark"), ("light", "light"), ("auto", "auto"),
                      ("彩虹", "auto")):
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"theme": val}, f)
        got = m.load_config().get("theme")
        check("配置 theme=%r → %s" % (val, want), got == want, "实际 %r" % got)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"theme": 123}, f)
    check("theme 写成数字也不炸（退回 auto）",
          m.load_config().get("theme") == "auto")
finally:
    m.CONFIG_PATH = old_cfg_path
    try:
        os.remove(tmp)
    except Exception:
        pass

# 绘制：两套主题画出来的图必须不同，而且都能画出来
app = m.SnipApp()
app.full = Image.new("RGB", (400, 300), (200, 210, 220))
app.dark = Image.blend(app.full, Image.new("RGB", (400, 300), (0, 0, 0)), 0.45)


def build(theme):
    app.theme = theme
    app.pal = m.THEMES[theme]
    app._elem_cache.clear()
    out = {}
    out["hint"] = app._hint_img("松开后可点按钮 · Esc 取消")
    out["hint_accent"] = app._hint_img("长截图", True)
    box = (0, 0, 320, 48)
    rects = [("copy", "复制", (6, 6, 56, 36)),
             ("long_down", "长截图 ↓", (66, 6, 88, 36))]
    out["tb"] = app._toolbar_img(box, rects, None)
    out["tb_hot"] = app._toolbar_img(box, rects, "long_down")
    out["toast"] = app._toast_img("已复制 100 × 100", "ok")
    out["mag"] = app._mag_img(200, 150)
    out["frame"] = app._build_long_frame(300, 200, "截图中", "top", 0.5)[0]
    return out


imgs = {}
ok_draw = True
err = ""
for theme in ("light", "dark"):
    try:
        imgs[theme] = build(theme)
    except Exception as e:
        ok_draw = False
        err = "%s: %r" % (theme, e)
check("两套主题都能画出全部元素", ok_draw, err)
if ok_draw:
    same = [k for k in imgs["light"]
            if imgs["light"][k].tobytes() == imgs["dark"][k].tobytes()]
    check("两套主题画出来的图确实不同", not same,
          "相同: %s" % same if same else "")
    for k in ("hint", "tb", "toast", "mag"):
        check("%s 尺寸在两套主题下一致（几何不随主题变）" % k,
              imgs["light"][k].size == imgs["dark"][k].size,
              "%s vs %s" % (imgs["light"][k].size, imgs["dark"][k].size))
    # 缓存键必须带主题，否则切换主题后还是旧图
    app.theme = "light"
    app.pal = m.THEMES["light"]
    app._elem_cache.clear()
    a = app._hint_img("同一条文案")
    app.theme = "dark"
    app.pal = m.THEMES["dark"]
    b = app._hint_img("同一条文案")
    check("切换主题后同文案不会命中旧缓存", a.tobytes() != b.tobytes())

print()
print("== 3. 源码契约 ==")
src = open(SNIP, encoding="utf-8").read()
check("布局是纯函数 settings_layout", "def settings_layout(" in src)
check("open_settings 用布局函数 + 真实 DPI",
      "settings_layout(dpi" in src and "primary_dpi()" in src)
check("窗口外框按 DPI 计算（AdjustWindowRectExForDpi）",
      "AdjustWindowRectExForDpi" in src)
check("对话框字体按 DPI 缩放", "def _make_dlg_font" in src)
check("主题调色板存在", "THEMES = {" in src and '"light"' in src
      and '"dark"' in src)
check("开截前刷新主题", "self._refresh_theme()" in src)
check("保存设置时写入 theme", 'self.cfg["theme"] =' in src)
check("三态主题开关存在", "BS_AUTO3STATE" in src)

print()
print("-" * 64)
if FAILS:
    print("FAILED: %s" % ", ".join(FAILS))
    sys.exit(1)
print("ALL PASS  (%d 项)" % len(PASSED))
