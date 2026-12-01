"""驱动安装版验证「详细诊断开关 + 导出诊断包」。

流程：
1. 托盘 -> 设置，勾选「记录详细诊断」，点确定 -> 应弹系统确认框
2. 确认 -> 设置关闭，config.json: diag_verbose=true / diag_ack=1
3. 再开设置 -> 点「导出诊断报告…」 -> 桌面出现 zip
4. 解压断言：有 README.txt、report 里 verbose=True、全树无用户名、无明文标题
5. 关掉详细开关（不再弹框）-> 再导出一次 -> report 里 verbose=False

用法：python tests/e2e/e2e_diag.py
"""
import ctypes
import ctypes.wintypes as W
import glob
import importlib.util
import json
import os
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))


def find_snip():
    d = HERE
    for _ in range(6):
        p = os.path.join(d, "snip.pyw")
        if os.path.exists(p):
            return p
        d = os.path.dirname(d)
    raise SystemExit("找不到 snip.pyw")


spec = importlib.util.spec_from_file_location("snipmod", find_snip())
snip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snip)

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.FindWindowW.restype = ctypes.c_void_p
user32.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
user32.GetDlgItem.restype = ctypes.c_void_p
user32.GetDlgItem.argtypes = [ctypes.c_void_p, ctypes.c_int]
user32.SendMessageW.restype = ctypes.c_void_p
user32.SendMessageW.argtypes = [ctypes.c_void_p, W.UINT, ctypes.c_void_p,
                                ctypes.c_void_p]
user32.PostMessageW.argtypes = [ctypes.c_void_p, W.UINT, ctypes.c_void_p,
                                ctypes.c_void_p]
user32.IsWindow.argtypes = [ctypes.c_void_p]
user32.GetWindowTextW.argtypes = [ctypes.c_void_p, W.LPWSTR, ctypes.c_int]

WM_OPEN_SETTINGS = 0x8000 + 3
WM_COMMAND = 0x0111
BM_CLICK = 0x00F5
BM_GETCHECK = 0x00F0
CLS_SNIP = "SnipToolWindowClass"
CLS_DLG = "SnipToolSettingsClass"
IDC_OK = 1004
IDC_DIAG = 1011
IDC_DIAG_EXPORT = 1012
IDC_CANCEL = 1005
IDOK = 1

EXE_DIR = os.environ.get("SNIPTOOL_DIR") or os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "Programs", "SnipTool")
CFG = os.path.join(EXE_DIR, "config.json")


def wait_for(fn, timeout=8.0, step=0.05):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


def text_of(h):
    n = 512
    buf = ctypes.create_unicode_buffer(n)
    user32.GetWindowTextW(h, buf, n)
    return buf.value


def open_settings(tray):
    user32.PostMessageW(tray, WM_OPEN_SETTINGS, None, None)
    return wait_for(lambda: user32.FindWindowW(CLS_DLG, None), 6.0)


def click(dlg, cid):
    h = user32.GetDlgItem(dlg, cid)
    if not h:
        raise RuntimeError("找不到控件 %d" % cid)
    user32.PostMessageW(h, BM_CLICK, None, None)
    return h


def wait_msgbox(exclude, timeout=6.0):
    def probe():
        h = user32.FindWindowW("#32770", None)
        if h and h != exclude and text_of(h).startswith("开启详细诊断"):
            return h
        return None
    return wait_for(probe, timeout)


def cfg():
    with open(CFG, encoding="utf-8") as f:
        return json.load(f)


def newest_zip(after_ts):
    dirs = [snip._known_desktop(),
            os.path.join(os.path.expanduser("~"), "Desktop"),
            os.environ.get("OneDrive", "") and
            os.path.join(os.environ["OneDrive"], "Desktop"),
            os.path.join(os.environ.get("PUBLIC", r"C:\Users\Public"),
                         "Desktop"),
            EXE_DIR]
    best = None
    for d in dirs:
        if not d:
            continue
        for p in glob.glob(os.path.join(d, "SnipTool-diag-*.zip")):
            if os.path.getmtime(p) >= after_ts and (not best or
                                                    p > best):
                best = p
    return best


def main():
    fails = []
    tray = wait_for(lambda: user32.FindWindowW(CLS_SNIP, "SnipToolTray"), 4.0)
    if not tray:
        print("FAIL 找不到托盘窗口，程序没在跑？")
        return 1

    # 起点：确保详细诊断是关的
    dlg = open_settings(tray)
    if not dlg:
        print("FAIL 设置窗口打不开")
        return 1
    cb = user32.GetDlgItem(dlg, IDC_DIAG)
    if int(user32.SendMessageW(cb, BM_GETCHECK, None, None) or 0) == 1:
        click(dlg, IDC_DIAG)
        click(dlg, IDC_OK)
        time.sleep(1.0)

    # 1) 勾选 + 确定 -> 首次应弹确认框，已确认过则不应再弹
    acked = int(cfg().get("diag_ack") or 0) == 1
    dlg = open_settings(tray)
    click(dlg, IDC_DIAG)
    click(dlg, IDC_OK)
    box = wait_msgbox(dlg, 3.0)
    if acked:
        if box:
            fails.append("已确认过却又弹了确认框")
        else:
            print("PASS 已确认过，不再弹框")
    elif not box:
        fails.append("首次开启没有弹二次确认框")
    else:
        print("PASS 首次开启弹出确认框：%s" % text_of(box))
        user32.PostMessageW(box, WM_COMMAND, ctypes.c_void_p(IDOK), None)
        time.sleep(1.2)

    c = cfg()
    if c.get("diag_verbose") is True and c.get("diag_ack") == 1:
        print("PASS config: diag_verbose=true diag_ack=1")
    else:
        fails.append("config 没写对：verbose=%r ack=%r"
                     % (c.get("diag_verbose"), c.get("diag_ack")))

    if user32.IsWindow(dlg):
        print("info 设置窗口仍开着，先关掉")
        click(dlg, IDC_CANCEL)
        time.sleep(0.5)

    # 2) 导出
    dlg = open_settings(tray)
    t0 = time.time()
    click(dlg, IDC_DIAG_EXPORT)
    time.sleep(2.5)
    z = newest_zip(t0)
    if not z:
        fails.append("桌面没有出现诊断 zip")
    else:
        print("PASS 生成：%s" % z)
        snap = os.path.join(HERE, "diag_sample_copy.zip")
        with open(z, "rb") as src, open(snap, "wb") as dst:
            dst.write(src.read())
        with zipfile.ZipFile(z) as zf:
            names = zf.namelist()
            if "README.txt" not in names:
                fails.append("zip 里没有 README.txt")
            blob = b"".join(zf.read(n) for n in names)
            uname = (os.environ.get("USERNAME") or "").encode("utf-8")
            for bad in ([uname] if uname else []) + [b"title='"]:
                if bad in blob:
                    fails.append("zip 里仍有 %r" % bad)
            rep = zf.read("report.txt").decode("utf-8")
            if "verbose=True" not in rep:
                fails.append("report 里 verbose 不是 True")
            if "Nothing is uploaded" not in rep:
                fails.append("report 缺少不上传声明")
            print("info report 摘要：")
            for line in rep.splitlines()[:12]:
                print("    " + line)
        print("info 样本已复制到 %s" % snap)

    click(dlg, IDC_CANCEL)
    time.sleep(0.4)

    # 3) 关掉详细诊断：不应再弹框
    dlg = open_settings(tray)
    click(dlg, IDC_DIAG)
    click(dlg, IDC_OK)
    time.sleep(1.0)
    if wait_msgbox(dlg, 1.2):
        fails.append("第二次开关又弹了确认框")
    else:
        print("PASS 二次开关不再弹框")
    c = cfg()
    if c.get("diag_verbose") is False:
        print("PASS 已关闭：diag_verbose=false")
    else:
        fails.append("关闭后 config 仍是 %r" % (c.get("diag_verbose"),))

    # 4) 关闭状态再导一次
    dlg = open_settings(tray)
    t1 = time.time()
    click(dlg, IDC_DIAG_EXPORT)
    time.sleep(2.5)
    z2 = newest_zip(t1)
    if not z2:
        fails.append("第二次导出失败")
    else:
        with zipfile.ZipFile(z2) as zf:
            rep = zf.read("report.txt").decode("utf-8")
        if "verbose=False" in rep:
            print("PASS 关闭后 report: verbose=False")
        else:
            fails.append("关闭后 report 里 verbose 不是 False")
    click(dlg, IDC_CANCEL)

    print("-" * 46)
    for f in fails:
        print("FAIL " + f)
    if not fails:
        print("ALL PASS")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
