"""离线验证「长截图开关」：关掉后工具条只剩复制/保存，且配置能读写。

用法：python verify_long_toggle.py
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_snip():
    """向上找 snip.pyw，仓库整理前后、CI 与本地都能跑。"""
    d = HERE
    for _ in range(4):
        p = os.path.join(d, "snip.pyw")
        if os.path.isfile(p):
            return p
        d = os.path.dirname(d)
    raise SystemExit("找不到 snip.pyw（应从仓库根目录运行）")


SNIP = _find_snip()


def load_module():
    spec = importlib.util.spec_from_file_location("snipmod", SNIP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def case_toolbar(mod):
    app = mod.SnipApp()
    app.vx = app.vy = 0
    app.vw, app.vh = 1920, 1080
    app.sel = (100, 100, 500, 400)      # (x1, y1, x2, y2)

    app.long_enabled = True
    _box, rects_on = app._toolbar_layout()
    keys_on = [k for k, _l, _r in rects_on]

    app.long_enabled = False
    box, rects_off = app._toolbar_layout()
    keys_off = [k for k, _l, _r in rects_off]

    assert keys_on == ["copy", "save", "long_down", "long_up"], keys_on
    assert keys_off == ["copy", "save"], keys_off
    assert box[2] < _box[2], "关掉长截图后工具条应该变窄"
    # 按钮必须落在工具条背景内
    bx, by, bw, bh = box
    for _k, _l, (x, y, w, h) in rects_off:
        assert bx <= x and x + w <= bx + bw, (x, w, bw)
        assert by <= y and y + h <= by + bh, (y, h, bh)
    return True


def case_config_roundtrip(mod):
    fd, path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    old = mod.CONFIG_PATH
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"save_dir": "C:\\tmp", "long_enabled": False}, f)
        mod.CONFIG_PATH = path
        cfg = mod.load_config()
        assert cfg["long_enabled"] is False, cfg

        with open(path, "w", encoding="utf-8") as f:
            json.dump({"save_dir": "C:\\tmp"}, f)      # 老配置没有这个键
        assert mod.load_config()["long_enabled"] is True

        with open(path, "w", encoding="utf-8") as f:
            json.dump({"long_enabled": "false"}, f)    # 手改成字符串也认
        assert mod.load_config()["long_enabled"] is False
    finally:
        mod.CONFIG_PATH = old
        try:
            os.remove(path)
        except OSError:
            pass
    return True


def main():
    mod = load_module()
    fails = 0
    for fn in (case_toolbar, case_config_roundtrip):
        try:
            fn(mod)
            print("PASS %s" % fn.__name__)
        except Exception as e:
            fails += 1
            print("FAIL %s: %r" % (fn.__name__, e))
    print("fails=%d" % fails)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
