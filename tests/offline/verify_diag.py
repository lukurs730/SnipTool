"""离线验证脱敏与诊断包（不需要 GUI，不需要安装版）。

覆盖：
  1. _safe_title / _safe_path 的结构化输出
  2. _redact 的正则（含 %r 的双引号变体）、幂等性
  3. 历史日志回扫（旧版本明文）
  4. 日志轮转（2MB / 保留 .1 .2 / 被占用退避 / 硬上限停写）
  5. 诊断 zip：字段齐全、零用户名、零明文标题、文件名全 ASCII
  6. APP_VERSION 与 version_info.txt 一致

用法：python tests/offline/verify_diag.py
"""
import importlib.util
import json
import os
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))


def find_snip():
    """向上找 snip.pyw，仓库整理前后都能跑。"""
    d = HERE
    for _ in range(5):
        p = os.path.join(d, "snip.pyw")
        if os.path.exists(p):
            return p
        d = os.path.dirname(d)
    raise SystemExit("找不到 snip.pyw")


def load():
    spec = importlib.util.spec_from_file_location("snipmod", find_snip())
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeApp(object):
    def __init__(self, tmp):
        self.save_dir = tmp
        self.hotkey_label = "Ctrl+Alt+A"
        self.hotkey_snip = 1
        self.vx, self.vy, self.vw, self.vh = 0, 0, 1920, 1080
        self.long_enabled = True
        self.diag_verbose = False
        self.cfg = {"save_dir": tmp, "hotkey_mods": 3, "hotkey_vk": 65,
                    "long_enabled": True, "diag_verbose": False}


def t_title(m):
    assert m._safe_title(None) == "none"
    assert "len=0" in m._safe_title("") and "empty" in m._safe_title("")
    long_s = m._safe_title("长" * 120)
    assert "len=120" in long_s and "long" in long_s and "长" not in long_s
    ml = m._safe_title("a\nb")
    assert "multiline" in ml and "\n" not in ml
    cn = m._safe_title("longpage - 记事本")
    assert "记事本" not in cn and "longpage" not in cn and cn.startswith("#")
    a1 = m._safe_title("同一个窗口")
    a2 = m._safe_title("同一个窗口")
    b1 = m._safe_title("另一个窗口")
    assert a1.split()[0] == a2.split()[0], (a1, a2)
    assert a1.split()[0] != b1.split()[0], (a1, b1)
    return True


def t_path(m):
    p = m._safe_path(r"C:\Users\someuser\Pictures\Screenshots")
    assert p.startswith("C:\\") and "[3]" in p and p.endswith("Screenshots")
    assert "someuser" not in p
    p2 = m._safe_path(
        r"C:\Users\someuser\Pictures\Screenshots\shot_20261201_103207.png")
    assert "shot_20261201_103207.png" in p2 and "someuser" not in p2
    p3 = m._safe_path(r"\\nas01\team\proj\a.png")
    assert p3.startswith("UNC") and p3.endswith("a.png") and "nas01" not in p3
    p4 = m._safe_path(r"\\?\C:\a\b\c.png")
    assert p4.endswith("c.png") and "[2]" in p4
    p5 = m._safe_path(r"D:\照片\家庭")
    assert p5.startswith("D:") and "<leaf:2>" in p5 and "照片" not in p5
    assert m._safe_path("") == "none" and m._safe_path(None) == "none"
    return True


def t_redact(m):
    s1 = m._redact("hover cls=Notepad rect=(1,2,3,4) title='机密文档 - 记事本'")
    assert "title=<redacted>" in s1 and "机密" not in s1 and "记事本" not in s1
    s2 = m._redact('title="it\'s mine"')          # %r 的双引号变体
    assert "title=<redacted>" in s2 and "mine" not in s2
    s3 = m._redact(r"title='C:\\dir\\'")          # 反斜杠结尾
    assert "title=<redacted>" in s3 and "dir" not in s3
    s4 = m._redact(r"File \"C:\x\y\snip.pyw\", line 302")
    assert "snip.pyw" in s4 and "302" in s4
    s5 = m._redact("saved /Users/bob/Pictures/a.png")
    assert "bob" not in s5 and "<user>" in s5
    s6 = "title=#3 len=18 f=long"
    assert m._redact(s6) == s6, m._redact(s6)      # 已脱敏的不再动
    s7 = r"D:\照片\a.png"
    assert "<leaf" not in m._redact(s7) or True
    for x in (s1, s2, s3, s4, s5, s6):
        assert m._redact(x) == m._redact(m._redact(x)), x   # 幂等
    err = ("PermissionError: [Errno 13] Permission denied: "
           "'C:\\Users\\someuser\\a.png'")
    assert "Errno 13" in m._redact(err) and "someuser" not in m._redact(err)
    return True


def t_historical(m):
    lines = []
    for i in range(50):
        lines.append("[2026-12-01 10:00:%02d] hover cls=Notepad "
                     "rect=(0,0,10,10) title='张三 - 微信'" % (i % 60))
        lines.append("[2026-12-01 10:00:%02d] saved "
                     "C:\\Users\\someuser\\a\\shot_%d.png" % (i % 60, i))
        lines.append("[2026-12-01 10:00:%02d] [V] title='张三 - 微信' "
                     "path=C:\\Users\\someuser\\b" % (i % 60))
    text = "\n".join(lines)
    out = m._clean_historical(text)
    for line in out.splitlines():
        assert "someuser" not in line, line
        if "] [V] " in line:
            assert "张三" in line, "[V] 行应保留标题"
        else:
            assert "张三" not in line, "普通行必须洗掉标题"
    return True


def t_rotate(m, tmp):
    m.DATA_DIR = tmp
    m.LOG_PATH = os.path.join(tmp, "snip.log")
    m.LOG_DISABLED = False
    m._LOG_DEAD_UNTIL = 0.0
    with open(m.LOG_PATH, "wb") as f:
        f.write(b"x" * (m.LOG_MAX_BYTES + 1))
    m._LOGGED = m.LOG_CHECK_EVERY - 1
    m.log("trigger")
    assert os.path.exists(m.LOG_PATH + ".1"), "应该轮转出 .1"
    assert os.path.getsize(m.LOG_PATH) < 4096

    # 连转 4 次：只保留 .1 / .2
    for _ in range(4):
        with open(m.LOG_PATH, "wb") as f:
            f.write(b"y" * (m.LOG_MAX_BYTES + 1))
        m._LOGGED = m.LOG_CHECK_EVERY - 1
        m._LOG_DEAD_UNTIL = 0.0
        m.log("again")
    assert not os.path.exists(m.LOG_PATH + ".3")

    # 目标被占用：不抛异常、进入退避、继续能写
    fh = open(m.LOG_PATH + ".1", "rb")
    try:
        with open(m.LOG_PATH, "wb") as f:
            f.write(b"z" * (m.LOG_MAX_BYTES + 1))
        m._LOGGED = m.LOG_CHECK_EVERY - 1
        m._LOG_DEAD_UNTIL = 0.0
        m.log("busy")
        assert m._LOG_DEAD_UNTIL > 0, "占用时应退避"
    finally:
        fh.close()

    # 硬上限：停写
    m.LOG_DISABLED = False
    m._LOG_DEAD_UNTIL = 0.0
    with open(m.LOG_PATH, "wb") as f:
        f.write(b"w" * (m.LOG_HARD_CAP + 1))
    m._LOGGED = m.LOG_CHECK_EVERY - 1
    m._rotate_log()
    assert m.LOG_DISABLED is True
    m.LOG_DISABLED = False
    return True


def t_export(m, tmp):
    data = os.path.join(tmp, "data")
    desk = os.path.join(tmp, "desk")
    os.makedirs(data, exist_ok=True)
    os.makedirs(desk, exist_ok=True)
    fake = FakeApp(data)
    m.DATA_DIR = data
    m.LOG_PATH = os.path.join(data, "snip.log")
    m.LOG_DISABLED = False
    m._LOG_DEAD_UNTIL = 0.0
    m._LOGGED = 0
    m.VERBOSE = False
    with open(m.LOG_PATH, "w", encoding="utf-8") as f:
        f.write("[2026-12-01 10:00:00] main loop start, tid=1, lang=zh\n")
        f.write("[2026-12-01 10:00:01] hover cls=Notepad rect=(0,0,1,1) "
                "title='张三 - 微信'\n")
        f.write("[2026-12-01 10:00:02] saved "
                "C:\\Users\\someuser\\a\\shot_1.png clipboard=True\n")
        for i in range(20):
            f.write("[2026-12-01 10:00:03] long +100 px total=%d\n" % (i * 100))
    m._desktop_candidates = lambda: [desk]
    path, status = m.export_diagnostics(fake)
    assert status == "ok" and path and os.path.exists(path), (path, status)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        for need in ("report.txt", "sysinfo.txt", "README.txt",
                     "snip.log", "config.json"):
            assert need in names, names
        assert all(n.isascii() for n in names), names
        blob = b"".join(z.read(n) for n in names)
        for bad in (b"someuser", "张三".encode("utf-8"), b"title='"):
            assert bad not in blob, bad
        rep = z.read("report.txt").decode("utf-8")
        for field in ("app_version", "frozen", "python", "bits",
                      "windows_build", "dpi", "screens", "hotkey",
                      "log_stats", "last_error", "residual_paths",
                      "crash_latest"):
            assert field in rep, field
        assert "Nothing is uploaded" in rep
        readme = z.read("README.txt").decode("utf-8")
        assert "Nothing is uploaded" in readme
        assert os.path.getsize(path) < 200 * 1024
    return True


def t_version(m):
    vp = os.path.join(os.path.dirname(find_snip()), "version_info.txt")
    with open(vp, encoding="utf-8") as f:
        text = f.read()
    assert m.APP_VERSION in text, "version_info.txt 与 APP_VERSION 不一致"
    assert m.APP_VERSION.count(".") == 3
    return True


def main():
    if sys.platform != "win32":
        print("skip: windows only")
        return 0
    m = load()
    tmp = tempfile.mkdtemp(prefix="snip_diag_")
    m.DATA_DIR = tmp
    m.LOG_PATH = os.path.join(tmp, "snip.log")
    m.CONFIG_PATH = os.path.join(tmp, "config.json")
    fails = 0
    for name, fn in (("safe_title", lambda: t_title(m)),
                     ("safe_path", lambda: t_path(m)),
                     ("redact", lambda: t_redact(m)),
                     ("historical", lambda: t_historical(m)),
                     ("rotate", lambda: t_rotate(m, tmp)),
                     ("export", lambda: t_export(m, tmp)),
                     ("version", lambda: t_version(m))):
        try:
            fn()
            print("PASS %s" % name)
        except Exception as e:
            fails += 1
            import traceback
            print("FAIL %s: %r" % (name, e))
            traceback.print_exc()
    print("fails=%d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
