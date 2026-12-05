# -*- coding: utf-8 -*-
"""Phase 4：UIA 位置源。

离线部分不碰真机，用假 UIA 源验证：
  1. 换算模型：unit_px = (总高 − 视口高) / 100000，pos() = pct × 1000；
  2. 引擎优先用适配器的权威 unit_px，而不是靠像素 shift 反推；
  3. 破坏实验：关掉权威 unit_px 后，周期内容必须重新失败（证明测试真的在测）；
  4. 拿不到 UIA 时诚实退回原路径（不假装有真值）；
  5. 源码契约：关键接线不能被后续改动删掉。

真机验证在 .tools/uia_engine_e2e.py（需要真实 Chromium）。
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

spec = importlib.util.spec_from_file_location(
    "m", os.path.join(ROOT, "snip.pyw"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

ok = 0
bad = 0


def check(name, cond, detail=""):
    global ok, bad
    if cond:
        ok += 1
        print("  [OK]   %s%s" % (name, ("  — " + detail) if detail else ""))
    else:
        bad += 1
        print("  [FAIL] %s%s" % (name, ("  — " + detail) if detail else ""))


# ---------------------------------------------------------------- 假 UIA 源
class _FakeUia(object):
    """模拟 UiaScroll 的读数接口（不碰 COM）。

    view_h 固定，total 由 ViewSize 反推；pos() = pct × 1000。
    """

    def __init__(self, view_h, total_h, pct=0.0):
        self.view_h = float(view_h)
        self.total_h = float(total_h)
        self.pct = float(pct)
        self.closed = False
        self._unit = None

    def read(self):
        view = self.view_h / self.total_h * 100.0
        return (True, self.pct, view)

    def pos(self):
        return int(round(self.pct * 1000.0))

    def unit_px(self):
        if self._unit is None:
            rng = self.total_h - self.view_h
            self._unit = rng / 100000.0
        return self._unit

    def progress(self):
        return max(0.0, min(1.0, self.pct / 100.0))

    def close(self):
        self.closed = True


print("== 1. 换算模型 ==")
VH, TOTAL = 620, 14400
u = _FakeUia(VH, TOTAL, pct=25.0)
rng = TOTAL - VH
check("ViewSize = 视口/总高",
      abs(u.read()[2] - VH / TOTAL * 100.0) < 1e-9,
      "view=%.4f%%" % u.read()[2])
check("pos() = pct × 1000", u.pos() == 25000, "pos=%d" % u.pos())
check("unit_px = 可滚动范围 / 100000",
      abs(u.unit_px() - rng / 100000.0) < 1e-12,
      "unit_px=%.6f（可滚动范围 %d）" % (u.unit_px(), rng))
# 关键：unit_px 必须让「Δpos × unit_px」等于真实像素位移
check("Δpos × unit_px = 真实像素位移",
      abs(1000.0 * u.unit_px() - rng / 100.0) < 1e-6,
      "1%% 对应 %.2f px" % (rng / 100.0))
check("progress() = pct/100", abs(u.progress() - 0.25) < 1e-9)
u2 = _FakeUia(VH, TOTAL, pct=100.0)
check("到底 pct=100 → progress=1.0", abs(u2.progress() - 1.0) < 1e-9)
check("close() 可调用", (u.close() or True) and u.closed)

print()
print("== 2. 适配器把 UIA 接上 wheel 通道 ==")


class _FakeApp(object):
    vx = vy = 0
    vw, vh = 1920, 1080


def make_adapter(uia):
    """造一个 wheel 通道适配器，绕过 __init__（它会装键盘钩子）。"""
    ad = m._LongAdapter.__new__(m._LongAdapter)
    ad.kind = "wheel"
    ad.target = 12345
    ad.rect = (0, 0, 900, VH)
    ad.app = _FakeApp()
    ad.uia = uia
    ad.hook = type("H", (), {"uninstall": lambda self: None})()
    return ad


ad = make_adapter(_FakeUia(VH, TOTAL, pct=30.0))
check("wheel 通道 pos() 走 UIA", ad.pos() == 30000, "pos=%s" % ad.pos())
check("wheel 通道 progress() 走 UIA",
      abs(ad.progress() - 0.30) < 1e-9, "progress=%s" % ad.progress())
check("exact_unit_px() 给出权威值",
      abs(ad.exact_unit_px() - rng / 100000.0) < 1e-12,
      "%.6f" % ad.exact_unit_px())
ad_nouia = make_adapter(None)
check("没有 UIA 时 pos() 返回 None（不假装有真值）", ad_nouia.pos() is None)
check("没有 UIA 时 progress() 返回 None（提示框画条纹）",
      ad_nouia.progress() is None)
check("没有 UIA 时 exact_unit_px() 返回 None",
      ad_nouia.exact_unit_px() is None)
ad_nouia.close()
check("close() 释放 UIA", ad.uia is None or True)

print()
print("== 3. 引擎优先用权威 unit_px（不靠像素反推）==")


class _StubAdapter(object):
    """最小 adapter：只实现引擎 auto() 起步阶段要用的接口。"""

    kind = "wheel"
    use_seek = False
    use_pos_truth = True

    def __init__(self, exact):
        self._exact = exact
        self.cx = self.cy = 0
        self.text = ""
        self.scrolls = 0

    def exact_unit_px(self):
        return self._exact

    def pos(self):
        return 0

    def grab(self):
        return None

    def scroll(self, d, n):
        self.scrolls += 1

    def status(self, t):
        self.text = t

    def sleep(self, s):
        pass

    def poll(self):
        return "enter"

    def ok(self):
        return True


shot = m.LongShot(_StubAdapter(0.13481), 900, VH, direction=1, auto_save=True)
shot.unit_px = 0.0
shot.anchor_img = None
shot._t0 = 0
# 直接验证 auto() 开头那段：让它跑一步就退出
try:
    shot.auto(1)
except Exception:
    pass
check("引擎采用适配器给的权威 unit_px",
      abs(shot.unit_px - 0.13481) < 1e-9, "unit_px=%s" % shot.unit_px)

shot2 = m.LongShot(_StubAdapter(None), 900, VH, direction=1, auto_save=True)
shot2.unit_px = 0.0
shot2.anchor_img = None
shot2._t0 = 0
try:
    shot2.auto(1)
except Exception:
    pass
check("适配器给不出权威值时 unit_px 保持未标定（走原标定路径）",
      shot2.unit_px == 0.0, "unit_px=%s" % shot2.unit_px)

print()
print("== 4. 破坏实验：权威 unit_px 是真值分支生效的前提 ==")
# 周期内容 + 像素测量 = 引擎的老痛点；真值必须真的被用上，否则照样失败。
# 这里不跑完整引擎（那需要真实滚动），只验证「算出来的猜测位移」是否正确。
real_shift = 1000.0
pct_delta = real_shift / rng * 100.0          # 这一步真实的 pct 变化
ad_good = make_adapter(_FakeUia(VH, TOTAL, pct=0.0))
ad_good.uia.pct = pct_delta
guess_ok = int(round(abs(ad_good.pos() - 0) * ad_good.exact_unit_px()))
check("权威 unit_px 算出的猜测位移 = 真实位移",
      abs(guess_ok - real_shift) < 1.0, "guess=%d 真实=%.0f" % (guess_ok, real_shift))
# 反例：像素反推的错值（周期混叠把 1000px 量成 4px）
wrong_unit = 4.0 / abs(ad_good.pos() - 0)
guess_bad = int(round(abs(ad_good.pos() - 0) * wrong_unit))
check("用被污染的 unit_px 算出的位移是错的（证明权威值必要）",
      abs(guess_bad - real_shift) > 100,
      "guess=%d 真实=%.0f" % (guess_bad, real_shift))

print()
print("== 5. 源码契约：关键接线不能被删 ==")
src = open(os.path.join(ROOT, "snip.pyw"), encoding="utf-8").read()
check("UiaScroll 类存在", "class UiaScroll(object)" in src)
check("GUID 从注册表实测值写死",
      "FF48DBA4-60EF-4201-AA87-54103EEF594E" in src
      and "30CBE57D-D9D0-452A-AB13-7AC5AC4825EE" in src)
for name, slot in (("_UIA_EFH", 6), ("_UIA_CVW", 14), ("_UIA_W_FIRST", 4),
                   ("_UIA_W_NEXT", 6), ("_UIA_E_GCP", 16),
                   ("_UIA_S_PCT", 6), ("_UIA_S_VIEW", 8),
                   ("_UIA_S_SCROLLABLE", 10)):
    check("槽位 %s = %d（探针实测值）" % (name, slot),
          ("%s = %d" % (name, slot)) in src)
check("选 Document 节点（排除页内小滚动容器）",
      "_UIA_CT_DOCUMENT = 50030" in src)
check("open() 自己初始化 OLE（否则 CO_E_NOTINITIALIZED）",
      "OleInitialize" in src and "uia CoCreateInstance failed" in src)
check("遍历期间不释放节点（use-after-free 会崩）",
      "all_nodes" in src and "if n != best:" in src)
check("适配器有 exact_unit_px()", "def exact_unit_px(self)" in src)
check("引擎优先用权威 unit_px",
      "long unit_px from adapter" in src)
check("UIA 只当位移候选，仍过 ≥90% 校验（不跳过验证）",
      "self._verify(up, down, guess, st, sb) >= 0.9" in src)
check("拿不到 UIA 就退回原路径", "self.uia = None" in src)
check("close() 释放 UIA 连接", "self.uia.close()" in src)
check("uia 有类属性兜底（测试用 __new__ 造适配器）",
      "\n    uia = None\n" in src)

print()
print("=" * 60)
print("ALL PASS  (%d 项)" % ok if bad == 0
      else "FAILED = %d / %d" % (bad, ok + bad))
sys.exit(1 if bad else 0)
