# -*- coding: utf-8 -*-
"""长截图引擎的对抗性验收。

判据不是「像素完全相等」，而是**输出必须是页面的一段连续切片**：
内容重复、中间缺段、整体错位，都会让「用同一个偏移去比对」对不上。
引擎明确拒绝（只给一屏 + 说明原因）算通过；悄悄给出错图算失败。

用法：python tests/offline/verify_adversarial.py
"""
import importlib.util
import os
import sys
import time

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_snip():
    d = HERE
    for _ in range(4):
        p = os.path.join(d, "snip.pyw")
        if os.path.isfile(p):
            return p
        d = os.path.dirname(d)
    raise SystemExit("找不到 snip.pyw")


spec = importlib.util.spec_from_file_location("snipmod", _find_snip())
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

W, VH, ROW = 900, 481, 21
OK, TOL, PARTIAL, REFUSED, WRONG = "OK", "OK_TOL", "PARTIAL", "REFUSED", "WRONG"


def periodic_page(rows=400, dot=False, width=W):
    """整页每 21px 完全重复；dot=True 时每 7 行才出现一次差异。"""
    h = rows * ROW
    img = Image.new("RGB", (width, h), (250, 250, 252))
    d = ImageDraw.Draw(img)
    for i in range(rows):
        y = i * ROW
        d.rectangle([20, y + 5, min(420, width - 20), y + 15], fill=(120, 124, 132))
        d.line([(0, y + ROW - 1), (width, y + ROW - 1)], fill=(226, 228, 232))
        if dot:
            d.rectangle([40 + (i % 7) * 30, y + 7, 43 + (i % 7) * 30, y + 10],
                        fill=(30, 90, 200))
    return img


class Adv(object):
    """可编程假窗口：步长、抖动、非整数、动态内容、滚动动画、无限滚动。"""

    def __init__(self, page, ppn=63, start=0, steps=None, header=None,
                 footer=None, smear=0, mutate=None, grow=0, int_off=False,
                 vw=W, vh=VH):
        self.page = page
        self.vw, self.vh = vw, vh
        self.ppn = ppn
        self.steps = steps
        self.header, self.footer = header, footer
        self.smear = smear          # 每次滚动后先给几帧「滚动中途」的混合画面
        self.mutate = mutate
        self.grow = grow
        self.int_off = int_off
        self.start = start
        self.off = start
        self.max_off = max(0, page.height - vh)
        self.k = 0
        self.scrolls = 0
        self.prev_off = start
        self.text = ""
        self.grabs = 0
        self._smear_left = 0

    def grab(self):
        self.grabs += 1
        off = int(self.off) if self.int_off else int(round(self.off))
        if self._smear_left > 0:
            # 滚动动画的中途帧：每帧的混合比例和偏移都不同，
            # 引擎必须等到画面稳定（连续两帧一致）才取用
            k = self.smear - self._smear_left + 1
            self._smear_left -= 1
            a = self.page.crop((0, off, self.vw, off + self.vh))
            d2 = min(off + 2 * k, self.page.height - self.vh)
            b = self.page.crop((0, d2, self.vw, d2 + self.vh))
            img = Image.blend(a, b, 0.2 + 0.2 * k)
        else:
            img = self.page.crop((0, off, self.vw, off + self.vh)).copy()
        if self.mutate:
            self.mutate(self, img)
        if self.header is not None:
            img.paste(self.header, (0, 0))
        if self.footer is not None:
            img.paste(self.footer, (0, self.vh - self.footer.height))
        return img

    def scroll(self, d, n):
        self.scrolls += 1
        self.prev_off = self.off
        if self.steps:
            step = self.steps[self.k % len(self.steps)]
            self.k += 1
        else:
            step = self.ppn
        self.off = max(0, min(self.max_off, self.off + d * n * step))
        if self.grow and self.off >= self.max_off - 40:
            self.max_off = min(self.max_off + self.grow,
                               self.page.height - self.vh)
        self._smear_left = self.smear

    def status(self, t):
        self.text = t

    def ok(self):
        return True

    def sleep(self, s):
        pass

    def poll(self):
        if self.off >= self.max_off and self.max_off > 0:
            return "enter"
        if self.scrolls >= 2 and self.off == self.prev_off:
            return "enter"
        return None


def slice_match(out, page, x1=None):
    """输出是不是 page 的连续切片。返回 (最佳起始偏移, 吻合比例)。

    x1 给定时只比较 x1 之前的列：滚动条滑块那一列本来就不属于页面内容
    （它每一步都在动，输出里自然是一段段错位的滑块）。
    """
    # 输出可能比页面窄几个像素（静态面板被裁掉时边界会内收），允许 ±8
    if abs(out.width - page.width) > 8:
        return -1, 0.0
    wcmp = min(out.width, page.width)
    if x1 is not None:
        wcmp = min(wcmp, int(x1))
    so = m._row_sigs(out, 0, wcmp)
    sp = m._row_sigs(page, 0, wcmp)
    pos = {}
    for y, sg in enumerate(sp):
        pos.setdefault(sg, []).append(y)
    votes = {}
    step = 3
    sampled = 0
    span = page.height - len(so)
    for y in range(0, len(so), step):
        sampled += 1
        # 周期内容里同一个签名会出现几百次，不能截断，否则永远找不到真偏移
        for p in pos.get(so[y], []):
            o = p - y
            if 0 <= o <= span:
                votes[o] = votes.get(o, 0) + 1
    if not votes:
        return -1, 0.0
    best_o = max(votes.items(), key=lambda kv: (kv[1], -kv[0]))[0]
    # 用精确逐行比对复核，不拿投票数当吻合率
    hits = 0
    for y in range(0, len(so), step):
        # 允许 ±1 行：非整数步长/平滑滚动会让接缝差一个像素，
        # 但重复、缺段、错位都远超 1 行，不会被这个容差放过
        for o in (best_o + y, best_o + y - 1, best_o + y + 1):
            if 0 <= o < len(sp) and so[y] == sp[o]:
                hits += 1
                break
    return best_o, hits / float(max(1, sampled))


def run_case(name, ad, expect_start=None, exact=True, need_ratio=0.97):
    shot = m.LongShot(ad, ad.vw, ad.vh, exact=exact, direction=1)
    shot.keep_limit = 0.5
    shot.step_gap = 0
    try:
        out = shot.run()
    except Exception as e:
        return WRONG, "CRASH %s" % e
    if out is None or not shot.parts:
        return REFUSED, "只给一屏 reason=%s msg=%r" % (shot.reason, ad.text)
    off, ratio = slice_match(out, page_of(ad), )
    detail = "size=%s 切片起点=%s 吻合=%.3f parts=%d reason=%s" % (
        out.size, off, ratio, len(shot.parts), shot.reason)
    if ratio < 0.9:
        return WRONG, detail
    if expect_start is not None and abs(off - expect_start) > 8:
        return WRONG, detail + " 起点偏了"
    if shot.reason in ("unverified", "limit", "timeout", "periodic"):
        return PARTIAL, detail
    if ratio >= need_ratio:
        return OK, detail
    return TOL, detail


def page_of(ad):
    return ad.page


def clock_header():
    hdr = Image.new("RGB", (W, 72), (46, 46, 50))
    d = ImageDraw.Draw(hdr)
    d.rectangle([14, 20, 400, 46], fill=(70, 70, 76))
    return hdr


class _ScrollbarAdapter(Adv):
    """内容每行唯一 + 右侧一条**跟着滚动位置移动**的滑块。

    真实控件就是这样：滚动条在截图区里面，滑块每一步都在动。整宽行签名会被
    它污染——真机实测 884 宽里只有 15 列在对齐后仍不同，却把吻合率从 1.0 拉到
    0.873（< 0.9 门槛），于是所有候选都被判不可信，29 段后就 unverified。
    """

    def __init__(self, page, vw=W, vh=VH, ppn=63, sb_w=15):
        Adv.__init__(self, page, ppn=ppn, start=0, vw=vw, vh=vh)
        self.sb_w = sb_w

    def grab(self):
        img = Adv.grab(self)
        d = ImageDraw.Draw(img)
        thumb = max(24, int(self.vh * self.vh / float(self.page.height)))
        span = max(1, self.max_off)
        y = int((self.vh - thumb) * self.off / float(span))
        d.rectangle([self.vw - self.sb_w, y, self.vw - 1, y + thumb - 1],
                    fill=(120, 124, 132))
        return img


def unique_page(rows=200, width=W):
    """每行颜色唯一编码行号：没有混叠候选，也没有纯空白/纯条纹的列区间。

    故意不用 m._test_page：它有大片纯背景条纹（周期 28）和空白列，
    会在未标定阶段产生一堆能通过校验的混叠候选，把「滚动条污染」这个
    故障和别的失败模式混在一起，测出来的东西就不干净了。
    """
    h = rows * ROW
    img = Image.new("RGB", (width, h))
    px = img.load()
    for y in range(h):
        c = (y & 0xFF, (y >> 8) & 0xFF, 200)
        for x in range(width):
            px[x, y] = c
    return img


def run_chrome_case():
    """滚动条滑块场景：必须能拼完整页，且不能因为滑块而 unverified。"""
    page = unique_page()
    ad = _ScrollbarAdapter(page)
    shot = m.LongShot(ad, W, VH, exact=True, direction=1)
    shot.keep_limit = 0.5
    shot.step_gap = 0
    out = shot.run()
    if out is None or not shot.parts:
        return REFUSED, "只给一屏 reason=%s" % shot.reason
    off, ratio = slice_match(out, page, x1=W - 20)
    detail = ("size=%s 切片起点=%s 吻合=%.3f parts=%d reason=%s 测量列=%d..%d"
              % (out.size, off, ratio, len(shot.parts), shot.reason,
                 shot.mx0, shot.mx1))
    if ratio < 0.9:
        return WRONG, detail
    if shot.reason in ("unverified", "periodic", "limit", "timeout"):
        return PARTIAL, detail
    return (OK if ratio >= 0.97 else TOL), detail


def main():
    cases = []

    cases.append(("周期内容 一格3行", Adv(periodic_page(), ppn=63),
                  None, True, 0.97))
    cases.append(("周期内容 一格1行", Adv(periodic_page(), ppn=21),
                  None, True, 0.97))
    cases.append(("周期+7行差异 一格3行", Adv(periodic_page(dot=True), ppn=63),
                  0, True, 0.97))
    cases.append(("周期+7行差异 一格7行", Adv(periodic_page(dot=True), ppn=147),
                  None, True, 0.97))
    cases.append(("步长抖动 63/60/66/55",
                  Adv(periodic_page(dot=True), steps=[63, 60, 66, 55]),
                  0, True, 0.97))
    cases.append(("非整数步长 63.5",
                  Adv(periodic_page(dot=True), ppn=63.5, int_off=True),
                  0, True, 0.95))
    cases.append(("滚动动画 前3帧是混合帧",
                  Adv(periodic_page(dot=True), ppn=63, smear=3),
                  0, True, 0.97))

    def mutate(ad, img):
        # 每帧位置都不同的浮层（时间戳、输入中提示、悬浮按钮）
        d = ImageDraw.Draw(img)
        y = 100 + (ad.grabs % 5) * 7
        d.rectangle([430, y, 620, y + 15], fill=(200, 40, 40))
    cases.append(("动态内容 每帧变一行",
                  Adv(periodic_page(dot=True), ppn=63, mutate=mutate),
                  0, True, 0.9))
    cases.append(("固定页头在框内",
                  Adv(periodic_page(dot=True), ppn=63, header=clock_header()),
                  72, False, 0.95))
    cases.append(("无限滚动 内容不断变长",
                  Adv(periodic_page(dot=True, rows=600), ppn=63, grow=300),
                  None, True, 0.9))

    # 多栏：只有左边 340px 在滚，右边整块静态
    PANE = 340
    right = Image.new("RGB", (W, VH), (243, 244, 247))
    d = ImageDraw.Draw(right)
    d.rectangle([PANE, 0, W, VH], fill=(238, 240, 244))
    for i in range(12):
        d.rectangle([PANE + 20, 90 + i * 40, W - 20, 110 + i * 40],
                    outline=(180, 184, 190))
    pane_page = periodic_page(dot=True, width=PANE)
    ad = Adv(pane_page, ppn=63, start=0, vw=PANE, vh=VH)
    ad.full_page = pane_page
    cases.append(("多栏只滚左栏", ad, 0, True, 0.97))

    bad = 0
    print("%-26s %-8s %s" % ("场景", "判定", "细节"))
    print("-" * 104)
    for name, ad, expect_start, exact, need in cases:
        if name == "多栏只滚左栏":
            # 这个用例要验证「输出被裁到真正在滚的那一栏」，单独跑
            shot = m.LongShot(_PaneAdapter(pane_page, right, PANE),
                              W, VH, exact=True, direction=1)
            shot.keep_limit = 0.5
            shot.step_gap = 0
            out = shot.run()
            if out is None or not shot.parts:
                verdict, detail = REFUSED, "只给一屏 reason=%s" % shot.reason
            else:
                off, ratio = slice_match(out, pane_page)
                detail = "size=%s 切片起点=%s 吻合=%.3f" % (out.size, off, ratio)
                ok = (abs(out.size[0] - PANE) <= 8 and ratio >= 0.97
                      and abs(off - 0) <= 8)
                verdict = OK if ok else WRONG
        else:
            verdict, detail = run_case(name, ad, expect_start, exact, need)
        if verdict == WRONG:
            bad += 1
        print("%-26s %-8s %s" % (name, verdict, detail))

    # 滚动条滑块：真实控件的滚动条就在截图区里，而且每一步都跟着滚
    verdict, detail = run_chrome_case()
    if verdict == WRONG:
        bad += 1
    print("%-26s %-8s %s" % ("滚动条滑块跟着滚", verdict, detail))

    # 破坏实验：把「剔掉贴边 chrome 条带」关掉，这个用例必须不再 OK，
    # 否则说明这条测试根本没在测这个修复。
    real_exclude = m.LongShot._exclude_chrome
    m.LongShot._exclude_chrome = lambda self, *a, **k: False
    try:
        v2, d2 = run_chrome_case()
    finally:
        m.LongShot._exclude_chrome = real_exclude
    print("%-26s %-8s %s" % ("破坏实验 关掉chrome剔除", v2, d2))
    caught = v2 != OK
    if not caught:
        bad += 1
        print("   !! 破坏实验没被抓到：关掉剔除后竟然还是 OK")

    print("-" * 104)
    print("WRONG = %d / %d （REFUSED/PARTIAL 属于可接受：宁可失败也不造假）"
          % (bad, len(cases) + 2))
    return 1 if bad else 0


class _PaneAdapter(Adv):
    """左栏滚动、右栏整块静态的假窗口。"""

    def __init__(self, page, right, pane_w):
        Adv.__init__(self, page, ppn=63, start=0, vw=W, vh=VH)
        self.right = right
        self.pane_w = pane_w

    def grab(self):
        self.grabs += 1
        vp = self.right.copy()
        vp.paste(self.page.crop((0, self.off, self.pane_w,
                                 self.off + self.vh)), (0, 0))
        return vp


def _wrap_pane(page, right, pane_w):
    return _PaneAdapter(page, right, pane_w)


if __name__ == "__main__":
    sys.exit(main())
