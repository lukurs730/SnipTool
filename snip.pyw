# -*- coding: utf-8 -*-
"""
截图工具 / Screenshot Tool
纯 Win32 API 实现的轻量截图工具，无 tkinter 依赖。

默认热键 Ctrl+Alt+A：框选 -> 复制到剪贴板 + 存 PNG
托盘右键可打开「设置」修改保存目录与快捷键。
"""

import ctypes
import faulthandler
import hashlib
import io
import json
import os
import platform
import re
import sys
import threading
import time
import traceback
import zipfile
from ctypes import wintypes

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageGrab, ImageStat

try:                       # Pillow 10 之后 BOX 搬进了 Resampling
    _BOX = Image.Resampling.BOX
except AttributeError:     # pragma: no cover
    _BOX = Image.BOX

APP_DIR = os.path.dirname(os.path.abspath(sys.argv[0]))
FROZEN = bool(getattr(sys, "frozen", False))

DEFAULT_SAVE_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots")
DEFAULT_HOTKEY_MODS = 0x0002 | 0x0001
DEFAULT_HOTKEY_VK = 0x41


def _pick_data_dir():
    """优先写在程序目录（绿色版），不可写时退回 LOCALAPPDATA。"""
    cands = [APP_DIR]
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cands.append(os.path.join(local, "SnipTool"))
    for cand in cands:
        try:
            os.makedirs(cand, exist_ok=True)
            probe = os.path.join(cand, ".write_probe")
            with open(probe, "w") as f:
                f.write("1")
            os.remove(probe)
            return cand
        except Exception:
            continue
    return os.path.expanduser("~")


DATA_DIR = _pick_data_dir()
LOG_PATH = os.path.join(DATA_DIR, "snip.log")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")


def _data_path(name):
    """DATA_DIR 下的文件路径。运行时再算，测试里改 DATA_DIR 就跟着变。"""
    return os.path.join(DATA_DIR, name)


APP_VERSION = "1.13.0.0"
LOG_MAX_BYTES = 2 * 1024 * 1024        # 单文件上限，超了轮转
LOG_KEEP = 3                            # snip.log / .1 / .2
LOG_CHECK_EVERY = 64                    # 每写这么多次才 stat 一次
LOG_HARD_CAP = 20 * 1024 * 1024         # 轮转长期失败时直接停写
LOG_DEAD_SECONDS = 600                  # 被占用后 10 分钟内不再试
LOG_TAIL_BYTES = 512 * 1024             # 诊断包只带尾部这么多
LOG_HEAD_LINES = 40                     # 头部启动上下文
CRASH_KEEP = 5
VERBOSE_MAX_SECONDS = 7 * 86400

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
ole32.OleInitialize.restype = ctypes.c_long
ole32.OleInitialize.argtypes = [ctypes.c_void_p]
ole32.OleUninitialize.restype = None
ole32.OleUninitialize.argtypes = []
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except Exception:
    dwmapi = None


# ---------------------------------------------------------------- 多语言
STRINGS = {
    "zh": {
        "app": "截图工具",
        "tray_tip": "截图工具 · {hk} 截图",
        "menu_snip": "截图\t{hk}",
        "menu_settings": "设置…",
        "menu_folder": "打开截图文件夹",
        "menu_exit": "退出",
        "toast_ready": "截图已就绪 · {hk}",
        "toast_copied": "已复制 {size} · Ctrl+V 粘贴",
        "toast_saved_only": "已保存 {size}（剪贴板写入失败）",
        "toast_clip_fail": "复制失败（剪贴板被占用）",
        "toast_file_only": "已保存 {size} · 图片\\截图",
        "toast_running": "截图工具已在运行 · {hk}",
        "toast_no_hotkey": "快捷键注册失败，可能被其他程序占用",
        "dlg_title": "设置",
        "dlg_save_dir": "截图保存位置",
        "dlg_browse": "浏览…",
        "dlg_hotkey": "截图快捷键",
        "dlg_hint": "点右侧按钮后直接按组合键",
        "dlg_waiting": "请按组合键…",
        "dlg_ok": "确定",
        "dlg_cancel": "取消",
        "dlg_need_mod": "快捷键需包含 Ctrl / Alt / Shift / Win 至少一个",
        "dlg_long": "启用长截图（实验性）",
        "dlg_long_hint": "",
        "dlg_theme": "深色界面（半选 = 跟随系统）",
        "dlg_theme_hint": "",
        "hint_long_off": "长截图已在设置里关闭",
        "dlg_diag": "记录详细诊断（含窗口标题原文）",
        "dlg_diag_hint": "开启后日志会记录窗口标题原文，只存本机、不上传。\n排查完请关闭。",
        "dlg_diag_export": "导出诊断报告…",
        "dlg_diag_working": "正在生成…",
        "dlg_diag_confirm_title": "开启详细诊断？",
        "dlg_diag_confirm": (
            "开启后，日志会把窗口标题原文写进本机文件，例如：\n"
            "  · 聊天对象名、群名\n"
            "  · 文档名、网页标题\n"
            "  · 完整的文件路径\n\n"
            "这些内容只写入本机日志，程序不会上传任何数据。\n"
            "是否公开、发给谁，完全由你决定。\n"
            "排查结束后请关闭此开关，并删除已生成的日志和诊断包。\n\n"
            "仍要开启吗？"),
        "toast_diag_on": "详细诊断已开启 · 日志会记录窗口标题，排查完请关掉",
        "toast_diag_off": "详细诊断已关闭",
        "diag_ok": "诊断报告已生成 · {name}（桌面）",
        "diag_fallback": "桌面不可写 · 已生成到 {dir}",
        "diag_fail": "诊断报告生成失败",
        "toast_prev_crash": "上次异常退出 · 设置里可导出诊断报告",
        "toast_prev_kill": "上次没有正常退出",
        "dlg_bad_dir": "保存位置无效或无法创建",
        "dlg_busy": "该快捷键已被其他程序占用",
        "hint_free": "把鼠标移到窗口上单击选中 · 按住拖动可自由框选",
        "hint_window": "单击选中此窗口 · 拖动自由框选 · Esc 取消",
        "hint_drag": "松开后可点按钮 · Esc 取消",
        "hint_long_box": "回车 / 空格 开始长截图 · 拖动可改框 · Esc 取消",
        "hint_long_box_i": "回车 / 空格 开始 · 框内不再自动找固定栏 · 拖动可改框 · Esc 取消",
        "hint_long_box_edge": "框压到窗口边缘了：工具栏/状态栏会被逐段拼进长图 · 拖动往里收一点再回车",
        "hint_sel": "点按钮完成 · 方向键微调（Shift=10px，Ctrl=整体移动）· 回车=复制 · 空格=长截图↓ · Esc 取消",
        "mag_on": "放大镜已开启 · M 键可关",
        "mag_off": "放大镜已关闭 · M 键可开",
        "long_cancel_btn": "取消",
        "tb_copy": "复制",
        "tb_save": "保存",
        "tb_long_down": "长截图 ↓",
        "tb_long_up": "长截图 ↑",
        "toast_long_saved": "长图已保存 {size} · 已复制到剪贴板",
        "toast_long_box_need": "这个框里没有可滚动的内容 · 拖一个框把滚动区域圈进来",
        "long_tip": "已拼 {h} px（+{d}）· Enter 停止并保存 · Esc 放弃",
        "long_pick": "待命 · 按 ↓ 向下 / ↑ 向上开始 · Enter 停止并保存 · Esc 取消",
        "long_auto": "↓ 截图中 · 已拼 {h} px · 第 {n} 段 · Enter 停止并保存 · Esc 放弃",
        "long_auto_up": "↑ 截图中 · 已拼 {h} px · 第 {n} 段 · Enter 停止并保存 · Esc 放弃",
        "long_end": "已到底 · 共 {h} px · 正在保存",
        "long_end_up": "已到顶 · 共 {h} px · 正在保存",
        "long_stopped": "已停止 · 共 {h} px · 正在保存",
        "long_noscroll": "这个控件没有响应滚动 · 只能保存当前这一屏",
        "long_periodic": "页面没有滚动，或内容高度重复到无法确定位移 · 只能保存当前这一屏",
        "toast_long_unverified": " · 有一段无法确认对齐，已在前面停下",
        "long_edge_up": "已经到顶了，上面没有更多内容 · 先保存当前这一屏",
        "long_edge_down": "已经到底了，下面没有更多内容 · 先保存当前这一屏",
        "long_flip_down": "已到顶 · 自动改为向下截取 · Esc 放弃",
        "long_flip_up": "已到底 · 自动改为向上截取 · Esc 放弃",
        "long_toocoarse": "它一次跳得太多，中间接不上 · 建议用它自己的长截图",
        "long_dir_locked": "反方向会把已截的内容重复一遍 · Enter 停止并保存或 Esc 放弃",
        "long_slow": "已拼 {h} px · 这一步跨太大，中间可能缺一段",
        "toast_long_need": "先把鼠标移到要长截图的窗口上",
        "toast_long_unsupported": "这个窗口不支持自动长截图（游戏或带反作弊的程序会被跳过）· 可以直接单击截整窗",
        "toast_long_fail": "没有拼到内容",
        "toast_long_cancel": "已取消长截图",
        "toast_long_black": "抓不到这个窗口的画面（独占全屏）· 改成无边框窗口再试",
        "toast_long_limit": " · 已达长度上限，自动结束",
        "toast_long_gaps": " · {n} 段可能未拼上（一次滚太多）",
        "toast_long_timeout": " · 超过 10 分钟，已自动结束",
        "toast_long_single": " · 未拼接（只有一屏）",
    },
    "en": {
        "app": "Screenshot Tool",
        "tray_tip": "Screenshot Tool · {hk}",
        "menu_snip": "Capture\t{hk}",
        "menu_settings": "Settings…",
        "menu_folder": "Open Screenshots Folder",
        "menu_exit": "Exit",
        "toast_ready": "Ready · {hk}",
        "toast_copied": "Copied {size} · press Ctrl+V",
        "toast_saved_only": "Saved {size} (clipboard failed)",
        "toast_clip_fail": "Copy failed (clipboard busy)",
        "toast_file_only": "Saved {size} · Pictures\\Screenshots",
        "toast_running": "Screenshot Tool is already running · {hk}",
        "toast_no_hotkey": "Hotkey unavailable, maybe taken by another app",
        "dlg_title": "Settings",
        "dlg_save_dir": "Save folder",
        "dlg_browse": "Browse…",
        "dlg_hotkey": "Capture hotkey",
        "dlg_hint": "Click the button, then press your keys",
        "dlg_waiting": "Press keys…",
        "dlg_ok": "OK",
        "dlg_cancel": "Cancel",
        "dlg_need_mod": "Hotkey needs at least one of Ctrl / Alt / Shift / Win",
        "dlg_long": "Enable long screenshot (experimental)",
        "dlg_long_hint": "",
        "dlg_theme": "Dark UI (half-checked = follow system)",
        "dlg_theme_hint": "",
        "hint_long_off": "Long screenshot is off in Settings",
        "dlg_diag": "Verbose diagnostics (window titles)",
        "dlg_diag_hint": "Window titles will be logged as-is. Local only, never\nuploaded. Turn it off when you are done.",
        "dlg_diag_export": "Export diagnostics…",
        "dlg_diag_working": "Generating…",
        "dlg_diag_confirm_title": "Enable verbose diagnostics?",
        "dlg_diag_confirm": (
            "Window titles will be written to the local log as-is, e.g.\n"
            "  - chat / group names\n"
            "  - document names and page titles\n"
            "  - full file paths\n\n"
            "This stays on this machine. Nothing is uploaded.\n"
            "Whether to share it is entirely up to you.\n"
            "Turn the switch off and delete the log when you are done.\n\n"
            "Enable anyway?"),
        "toast_diag_on": "Verbose diagnostics ON · window titles will be logged",
        "toast_diag_off": "Verbose diagnostics OFF",
        "diag_ok": "Diagnostics saved · {name} (Desktop)",
        "diag_fallback": "Desktop not writable · saved to {dir}",
        "diag_fail": "Failed to build diagnostics",
        "toast_prev_crash": "Last run crashed · export diagnostics in Settings",
        "toast_prev_kill": "Last run did not exit cleanly",
        "dlg_bad_dir": "Invalid folder or cannot create it",
        "dlg_busy": "This hotkey is already used by another app",
        "hint_free": "Hover a window and click to select it · or drag to select freely",
        "hint_window": "Click to select this window · drag to select freely · Esc",
        "hint_drag": "Release, then pick an action · Esc to cancel",
        "hint_long_box": "Enter / Space to start long capture · drag to adjust the box · Esc to cancel",
        "hint_long_box_i": "Enter / Space to start · no chrome auto-detect inside the box · drag to adjust · Esc",
        "hint_long_box_edge": "The box touches the window edge, so toolbars/status bars may repeat in the image · drag to inset it",
        "hint_sel": "Click a button · arrows nudge (Shift = 10px, Ctrl = move) · Enter = copy · Space = long ↓ · Esc",
        "mag_on": "Magnifier on · press M to hide",
        "mag_off": "Magnifier off · press M to show",
        "long_cancel_btn": "Cancel",
        "tb_copy": "Copy",
        "tb_save": "Save",
        "tb_long_down": "Long ↓",
        "tb_long_up": "Long ↑",
        "toast_long_saved": "Long image saved {size} · copied to clipboard",
        "toast_long_box_need": "Nothing scrollable inside this box · drag a box over the scrolling area",
        "long_tip": "{h} px (+{d}) · Enter stops & saves · Esc discard",
        "long_pick": "Standby · ↓ down / ↑ up to start · Enter stops & saves · Esc cancel",
        "long_auto": "↓ capturing · {h} px · part {n} · Enter stops & saves · Esc discard",
        "long_auto_up": "↑ capturing · {h} px · part {n} · Enter stops & saves · Esc discard",
        "long_end": "reached bottom · {h} px · saving",
        "long_end_up": "reached top · {h} px · saving",
        "long_stopped": "stopped · {h} px · saving",
        "long_noscroll": "This control did not scroll · saving the current screen only",
        "long_edge_up": "Already at the top, no more content above · saving the current screen",
        "long_edge_down": "Already at the bottom, no more content below · saving the current screen",
        "long_flip_down": "At the top · switching to downward capture · Esc to cancel",
        "long_flip_up": "At the bottom · switching to upward capture · Esc to cancel",
        "long_toocoarse": "It jumps too far per step to stitch · use its own long-capture instead",
        "long_dir_locked": "Going the other way would duplicate content · Enter stops & saves, or Esc to discard",
        "long_slow": "{h} px · one step jumped too far, a gap is possible",
        "toast_long_need": "Hover the window you want to capture first",
        "toast_long_unsupported": "Auto long capture is not available here (game / anti-cheat windows are skipped) · click to grab the window instead",
        "toast_long_fail": "Nothing captured",
        "toast_long_cancel": "Long capture cancelled",
        "toast_long_black": "Cannot capture this window (exclusive fullscreen) · switch it to borderless",
        "toast_long_limit": " · length limit reached",
        "toast_long_gaps": " · {n} segment(s) possibly missed",
        "toast_long_timeout": " · stopped after 10 minutes",
        "toast_long_single": " · not stitched (single screen)",
    },
}


def _detect_lang():
    try:
        if (kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x04:
            return "zh"
    except Exception:
        pass
    return "en"


LANG = _detect_lang()


def T(key, **kw):
    table = STRINGS.get(LANG) or STRINGS["en"]
    s = table.get(key) or STRINGS["en"].get(key, key)
    return s.format(**kw) if kw else s


# ---------------------------------------------------------------- 配置
def load_config():
    cfg = {
        "save_dir": DEFAULT_SAVE_DIR,
        "hotkey_mods": DEFAULT_HOTKEY_MODS,
        "hotkey_vk": DEFAULT_HOTKEY_VK,
        "long_enabled": True,
        "magnifier": True,
        "theme": "auto",
        "diag_verbose": False,
        "diag_verbose_ts": 0,
        "diag_ack": 0,
        "diag_seen_crash": "",
        "log_redacted_v": 0,
    }
    try:
        # utf-8-sig：容忍记事本/PowerShell 写入的 BOM
        with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)
    except Exception:
        return cfg
    if isinstance(raw, dict):
        d = raw.get("save_dir")
        if isinstance(d, str) and d.strip():
            cfg["save_dir"] = d.strip()
        try:
            cfg["hotkey_mods"] = int(raw.get("hotkey_mods", cfg["hotkey_mods"]))
            cfg["hotkey_vk"] = int(raw.get("hotkey_vk", cfg["hotkey_vk"]))
        except Exception:
            pass
        v = raw.get("long_enabled", True)
        if isinstance(v, str):          # 手工改过配置写成 "false" 也认
            v = v.strip().lower() not in ("", "0", "false", "no", "off")
        cfg["long_enabled"] = bool(v)

        # 放大镜：默认开。老配置没有这个键，一律走默认值。
        v = raw.get("magnifier", True)
        if isinstance(v, str):
            v = v.strip().lower() not in ("", "0", "false", "no", "off")
        cfg["magnifier"] = bool(v)

        # 主题：auto / light / dark。写坏了就退回 auto（跟随系统）。
        t = raw.get("theme", "auto")
        t = str(t).strip().lower() if isinstance(t, str) else "auto"
        cfg["theme"] = t if t in ("auto", "light", "dark") else "auto"

        # 诊断相关：老配置没有这些键，一律走默认值
        v = raw.get("diag_verbose", False)
        if isinstance(v, str):
            v = v.strip().lower() not in ("", "0", "false", "no", "off")
        cfg["diag_verbose"] = bool(v)
        try:
            cfg["diag_verbose_ts"] = int(raw.get("diag_verbose_ts") or 0)
            cfg["diag_ack"] = int(raw.get("diag_ack") or 0)
            cfg["log_redacted_v"] = int(raw.get("log_redacted_v") or 0)
        except Exception:
            pass
        sc = raw.get("diag_seen_crash")
        if isinstance(sc, str):
            cfg["diag_seen_crash"] = sc.strip()
    return cfg


def save_config(cfg):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        log("save_config error:\n" + traceback.format_exc())
        return False


def vk_label(vk):
    if 0x41 <= vk <= 0x5A:
        return chr(vk)
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x70 <= vk <= 0x87:
        return "F%d" % (vk - 0x6F)
    names = {
        0x20: "Space", 0x0D: "Enter", 0x09: "Tab", 0x1B: "Esc",
        0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
        0x24: "Home", 0x23: "End", 0x21: "PageUp", 0x22: "PageDown",
        0x2D: "Insert", 0x2E: "Delete", 0xC0: "`", 0xBD: "-", 0xBB: "=",
        0xDB: "[", 0xDD: "]", 0xDC: "\\", 0xBA: ";", 0xDE: "'",
        0xBC: ",", 0xBE: ".", 0xBF: "/",
    }
    return names.get(vk, "VK%02X" % vk)


def hotkey_label(mods, vk):
    parts = []
    if mods & MOD_CONTROL:
        parts.append("Ctrl")
    if mods & MOD_ALT:
        parts.append("Alt")
    if mods & MOD_SHIFT:
        parts.append("Shift")
    if mods & MOD_WIN:
        parts.append("Win")
    parts.append(vk_label(vk))
    return "+".join(parts)


# ---------------------------------------------------------------- 脱敏
# 日志会长期躺在用户机器上，也很可能被用户直接贴进 issue。原则是：
# 写入时就只留「能排查的结构信息」，不留内容；用户名任何时候都抹掉。
# 详细模式（默认关）只放开窗口标题原文，不放开用户名。
VERBOSE = False

_TITLE_IDS = {}

_LEAF_OK = re.compile(r"^[A-Za-z0-9._-]{1,32}$")
# %r 打出来的标题：含单引号时 Python 会改用双引号，两种形态都要吃
RE_TITLE = re.compile(r"""\btitle=("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")
RE_TITLE_BARE = re.compile(r"\btitle=(?![#<])([^\s]+)")
RE_WIN_USER = re.compile(
    r"(?i)\b([A-Za-z]:\\(?:Users|Documents and Settings)\\)"
    r"([^\\/\s'\"<>|:*?]+)")
RE_WIN_USER_FWD = re.compile(
    r"(?i)\b([A-Za-z]:/(?:Users|Documents and Settings)/)([^/\s'\"]+)")
RE_POSIX_USER = re.compile(r"(?<![A-Za-z0-9_])(/Users/|/home/)([^/\s'\"]+)")
# 中间段不含 [ ，这样已经脱敏成 C:\[3]\xxx 的结果不会被二次折叠（保证幂等）
RE_ABS_WIN = re.compile(
    r"(?i)\b([A-Za-z]:)\\((?:[^\\\s'\"|*?\r\n\[]+\\)+)([^\\\s'\"|*?\r\n]+)")
RE_UNC = re.compile(r"\\\\\?\\|\\\\[^\\\s'\"]+\\[^\\\s'\"]+\\")


def _safe_title(t):
    """窗口标题只留结构：`#3 len=18 f=long`。

    同一进程内同标题拿同一个编号，能看出「hover 一直命中同一个窗口」；
    编号离开本机就失去意义，所以日志被转发也反查不出标题内容。
    """
    if t is None:
        return "none"
    s = str(t)
    if VERBOSE:
        return repr(s)[:200]
    n = len(s)
    key = s.strip()
    tid = _TITLE_IDS.get(key)
    if tid is None:
        tid = len(_TITLE_IDS) + 1
        _TITLE_IDS[key] = tid
    flags = []
    if n == 0:
        flags.append("empty")
    if n > 80:
        flags.append("long")
    if "\n" in s or "\r" in s:
        flags.append("multiline")
    if "\t" in s:
        flags.append("tab")
    if any(ord(c) < 32 and c not in "\r\n\t" for c in s):
        flags.append("ctrl")
    out = "#%d len=%d" % (tid, n)
    if flags:
        out += " f=" + ",".join(flags)
    return out


def _safe_path(p, probe=False):
    """路径脱敏：盘符 + 隐藏段数 + 末段名（末段是 ASCII 且短才保留）。

    C:\\Users\\x\\Pictures\\Screenshots -> C:\\[3]\\Screenshots
    盘符/层级/文件名都在，用户名和中间目录全部折叠。
    """
    if p is None:
        return "none"
    s = str(p).strip()
    if not s:
        return "none"
    if s.startswith("\\\\?\\"):
        s = s[4:]
    extra = ""
    if probe:
        try:
            if os.path.isdir(s):
                extra = " w=rw" if os.access(s, os.W_OK) else " w=ro"
            else:
                extra = " w=missing"
        except OSError:
            extra = " w=?"
    drive, rest = os.path.splitdrive(s)
    segs = [x for x in rest.replace("/", "\\").split("\\") if x]
    unc = drive.startswith("\\\\")
    root = "UNC" if unc else (drive or "rel")
    leaf = segs[-1] if segs else ""
    hidden = max(0, len(segs) - 1) + (2 if unc else 0)
    leaf_out = leaf if _LEAF_OK.match(leaf) else ("<leaf:%d>" % len(leaf))
    out = root
    if hidden:
        out += "\\[%d]" % hidden
    if leaf_out:
        out += "\\" + leaf_out
    return out + extra


def _strip_own_username(text):
    """按本机账号名硬抹。账号名短于 3 个字符时跳过，否则会误伤普通单词。"""
    u = (os.environ.get("USERNAME") or os.environ.get("USER") or "").strip()
    if len(u) < 3:
        return text
    try:
        return re.sub(re.escape(u), "<user>", text, flags=re.I)
    except Exception:
        return text


def _redact(msg, keep_title=False):
    """把一条已格式化的日志文本里的敏感片段替换掉。必须是幂等的。"""
    try:
        s = str(msg)
        if not keep_title:
            s = RE_TITLE.sub("title=<redacted>", s)
            s = RE_TITLE_BARE.sub("title=<redacted>", s)
        s = RE_WIN_USER.sub(r"\1<user>", s)
        s = RE_WIN_USER_FWD.sub(r"\1<user>", s)
        s = RE_POSIX_USER.sub(r"\1<user>", s)
        s = RE_ABS_WIN.sub(r"\1\\…\\\3", s)
        s = RE_UNC.sub(r"\\\\<unc>\\", s)
        return _strip_own_username(s)
    except Exception:
        return "<log msg unprintable>"


def _clean_historical(text):
    """导出/迁移时对旧日志再洗一遍：详细模式写的行保留标题，但路径照洗。"""
    out = []
    for line in text.splitlines():
        if "] [V] " in line:
            out.append(_redact(line, keep_title=True))
        else:
            out.append(_redact(line))
    return "\n".join(out)


def _migrate_legacy_log():
    """升级后第一次启动：把旧版本写下的明文标题就地洗掉。

    老日志里可能已经有聊天对象名、文档名——改代码不会清掉历史，只能重写。
    """
    try:
        if not os.path.exists(LOG_PATH):
            return False
        size = os.path.getsize(LOG_PATH)
        with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
            if size > 8 * 1024 * 1024:          # 太大只洗尾部，别让启动卡住
                f.seek(size - 2 * 1024 * 1024)
                f.readline()
            text = f.read()
        if "title='" not in text and 'title="' not in text:
            return False
        cleaned = _clean_historical(text)
        cleaned += "\n[%s] legacy log redacted on upgrade\n" % time.strftime(
            "%Y-%m-%d %H:%M:%S")
        tmp = LOG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(cleaned)
        os.replace(tmp, LOG_PATH)
        return True
    except Exception:
        try:
            if os.path.exists(LOG_PATH + ".tmp"):
                os.remove(LOG_PATH + ".tmp")
        except Exception:
            pass
        return False


def _set_verbose(v, cfg=None):
    global VERBOSE
    VERBOSE = bool(v)
    if isinstance(cfg, dict):
        cfg["diag_verbose"] = VERBOSE
        cfg["diag_verbose_ts"] = int(time.time()) if VERBOSE else 0
    log("verbose diag %s" % ("ON: window titles will be logged"
                             if VERBOSE else "OFF"))


def _boot_log_state(cfg):
    """启动时读详细开关；超过 7 天自动关，避免用户开了忘记关。"""
    global VERBOSE
    v = bool(cfg.get("diag_verbose"))
    ts = int(cfg.get("diag_verbose_ts") or 0)
    if v and ts and time.time() - ts > 7 * 86400:
        cfg["diag_verbose"] = False
        cfg["diag_verbose_ts"] = 0
        VERBOSE = False
        save_config(cfg)
        log("verbose auto-off after 7 days")
        return
    VERBOSE = v
    if v:
        log("verbose diag ON: window titles will be logged until turned off")


# ---------------------------------------------------------------- 日志
_LOGGED = 0
_LOG_DEAD_UNTIL = 0.0
LOG_DISABLED = False


def _rotate_log():
    """2MB 轮转 .1/.2；被占用就退避 10 分钟；超过硬上限直接停写。

    绝不抛异常——日志出问题不能影响截图主流程。
    """
    global _LOG_DEAD_UNTIL, LOG_DISABLED
    now = time.time()
    try:
        size = os.path.getsize(LOG_PATH)
    except OSError:
        return
    if size > LOG_HARD_CAP:
        LOG_DISABLED = True
        return
    if now < _LOG_DEAD_UNTIL or size < LOG_MAX_BYTES:
        return
    try:
        last = "%s.%d" % (LOG_PATH, LOG_KEEP - 1)
        if os.path.exists(last):
            os.remove(last)
        for i in range(LOG_KEEP - 1, 0, -1):
            src = LOG_PATH if i == 1 else "%s.%d" % (LOG_PATH, i - 1)
            dst = "%s.%d" % (LOG_PATH, i)
            if os.path.exists(src):
                os.replace(src, dst)
    except OSError:
        _LOG_DEAD_UNTIL = now + LOG_DEAD_SECONDS


def log(msg):
    global _LOGGED
    if LOG_DISABLED:
        return
    try:
        text = _redact(str(msg), keep_title=VERBOSE)
        if VERBOSE:
            text = "[V] " + text
        _LOGGED += 1
        if _LOGGED >= LOG_CHECK_EVERY:
            _LOGGED = 0
            _rotate_log()
            if LOG_DISABLED:
                return
        with open(LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
    except Exception:
        pass


def _log_head(n=LOG_HEAD_LINES):
    """日志前 n 行：启动上下文（版本/热键/目录/语言）在最上面，截尾会丢。"""
    try:
        out = []
        with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
            for _i in range(n):
                line = f.readline()
                if not line:
                    break
                out.append(line.rstrip("\n"))
        return "\n".join(out)
    except OSError:
        return ""


def _log_tail(max_bytes=LOG_TAIL_BYTES):
    """日志尾部（默认 512KB）。返回 (text, total_bytes, total_lines)。"""
    try:
        size = os.path.getsize(LOG_PATH)
        with open(LOG_PATH, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
                f.readline()                 # 丢掉被截断的半行
            raw = f.read()
        text = raw.decode("utf-8", "replace")
        if not text.endswith("\n"):
            text = text.rsplit("\n", 1)[0]   # 丢弃正在写的残行
        return text, size, text.count("\n")
    except OSError:
        return "", 0, 0


# ---------------------------------------------------------------- 崩溃现场
_FAULT_FILE = None


def _crash_files():
    try:
        return sorted(n for n in os.listdir(DATA_DIR)
                      if n.startswith("crash_") and n.endswith(".txt"))
    except OSError:
        return []


def _prune_crashes():
    try:
        files = _crash_files()
        for n in files[:-CRASH_KEEP]:
            os.remove(os.path.join(DATA_DIR, n))
    except OSError:
        pass


def _newest_crash():
    files = _crash_files()
    return files[-1] if files else ""


def _write_crash_file(kind, text):
    """崩溃现场落盘（已脱敏），保留最近 CRASH_KEEP 个。"""
    try:
        name = "crash_%s_%d.txt" % (time.strftime("%Y%m%d_%H%M%S"), os.getpid())
        path = _data_path(name)
        head = ("kind=%s\nwhen=%s\npid=%d\nver=%s\nexe=%s\n---\n"
                % (kind, time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(),
                   APP_VERSION, _safe_path(sys.executable)))
        with open(path, "w", encoding="utf-8") as f:
            f.write(head + _redact(str(text)))
        _prune_crashes()
        return path
    except Exception:
        return ""


def _install_faulthandler():
    """硬崩溃（访问违例/栈溢出）只有 faulthandler 能留下栈。

    windowed + onefile 下 sys.stderr 是 None，必须显式给一个持久目录里的
    文件；二进制追加、无缓冲，崩溃瞬间才不会丢最后几行。
    """
    global _FAULT_FILE
    try:
        _FAULT_FILE = open(_data_path("crash_fault.log"), "ab", buffering=0)
        faulthandler.enable(file=_FAULT_FILE, all_threads=True)
        return True
    except Exception:
        return False


def _excepthook(tp, val, tb):
    text = "".join(traceback.format_exception(tp, val, tb))
    _write_crash_file("uncaught", text)
    log("uncaught exception:\n" + text)


def _thread_excepthook(args):
    text = "".join(traceback.format_exception(
        args.exc_type, args.exc_value, args.exc_traceback))
    _write_crash_file("thread", text)


def _install_crash_handlers():
    _install_faulthandler()
    try:
        sys.excepthook = _excepthook
        threading.excepthook = _thread_excepthook
    except Exception:
        pass


def _mark_run_start():
    try:
        with open(_data_path("running.flag"), "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "ts": int(time.time()),
                       "ver": APP_VERSION}, f)
    except Exception:
        pass


def _mark_run_clean():
    """正常退出。必须在 os._exit 之前调用，顺序反了每次都会被判成崩溃。"""
    try:
        os.remove(_data_path("running.flag"))
    except OSError:
        pass


def _last_run_abnormal(cfg):
    """上次是否非正常退出。返回 ("crash", 文件名) / ("kill", "") / ("", "")。"""
    if not os.path.exists(_data_path("running.flag")):
        return "", ""
    name = _newest_crash()
    if name and name != (cfg.get("diag_seen_crash") or ""):
        return "crash", name
    return "kill", ""


# ---------------------------------------------------------------- 诊断包
class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


FOLDERID_DESKTOP = "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"
KF_FLAG_DONT_VERIFY = 0x00004000


def _guid_from_str(s):
    p = s.split("-")
    g = GUID()
    g.Data1 = int(p[0], 16)
    g.Data2 = int(p[1], 16)
    g.Data3 = int(p[2], 16)
    b = bytes.fromhex(p[3] + p[4])
    for i in range(8):
        g.Data4[i] = b[i]
    return g


def _known_desktop():
    """SHGetKnownFolderPath(FOLDERID_Desktop)。

    只有它能正确处理 OneDrive 文件夹保护和企业重定向；拿 expanduser 拼
    "\\Desktop" 在那些机器上会指向一个空壳目录。
    """
    try:
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_void_p)]
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None
        ole32.OleInitialize.restype = ctypes.c_long
        ole32.OleInitialize.argtypes = [ctypes.c_void_p]
        ole32.OleUninitialize.restype = None
        hr_ole = ole32.OleInitialize(None)
        p = ctypes.c_void_p()
        try:
            hr = shell32.SHGetKnownFolderPath(
                ctypes.byref(_guid_from_str(FOLDERID_DESKTOP)),
                KF_FLAG_DONT_VERIFY, None, ctypes.byref(p))
            if hr == 0 and p.value:
                return ctypes.wstring_at(p.value)
            return ""
        finally:
            if p.value:
                ole32.CoTaskMemFree(p)
            if hr_ole == 0:
                ole32.OleUninitialize()
    except Exception:
        return ""


def _dir_writable(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".snip_probe")
        with open(probe, "wb") as f:
            f.write(b"1")
        os.remove(probe)
        return True
    except Exception:
        return False


def _desktop_candidates():
    out = []
    d = _known_desktop()
    if d:
        out.append(d)
    home = os.path.expanduser("~")
    out.append(os.path.join(home, "Desktop"))
    od = os.environ.get("OneDrive")
    if od:
        out.append(os.path.join(od, "Desktop"))
    pub = os.environ.get("PUBLIC") or r"C:\Users\Public"
    out.append(os.path.join(pub, "Desktop"))
    out.append(DATA_DIR)
    seen, uniq = set(), []
    for p in out:
        k = p.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def _gather_sysinfo(app):
    info = {"app_version": APP_VERSION, "frozen": FROZEN,
            "exe": _safe_path(sys.executable),
            "python": platform.python_version(),
            "bits": 8 * ctypes.sizeof(ctypes.c_void_p),
            "os": platform.platform()}
    try:
        info["windows_build"] = platform.win32_ver()[1]
    except Exception:
        info["windows_build"] = ""
    try:
        dpi = int(user32.GetDpiForSystem())
    except Exception:
        dpi = 96
    info["dpi"] = dpi
    info["scale"] = "%.2f" % (dpi / 96.0)
    try:
        info["screens"] = "count=%d virtual=(%d,%d,%d,%d)" % (
            user32.GetSystemMetrics(80), app.vx, app.vy, app.vw, app.vh)
    except Exception:
        info["screens"] = ""
    info["hotkey"] = app.hotkey_label
    info["hotkey_ok"] = bool(getattr(app, "hotkey_snip", None))
    info["save_dir"] = _safe_path(app.save_dir, probe=True)
    info["long_enabled"] = bool(getattr(app, "long_enabled", True))
    info["verbose"] = bool(getattr(app, "diag_verbose", False))
    return info


def _sysinfo_kv(app):
    info = _gather_sysinfo(app)
    keys = ("app_version", "frozen", "exe", "python", "bits", "os",
            "windows_build", "dpi", "scale", "screens", "hotkey",
            "hotkey_ok", "save_dir", "long_enabled", "verbose")
    return "\n".join("%s=%s" % (k, info.get(k, "")) for k in keys) + "\n"


def build_report(app, log_text, total_bytes, total_lines):
    """人读版报告。第一段必须是「本机生成、不上传、脱敏尽力而为」。"""
    info = _gather_sysinfo(app)
    lines = [
        "snip diag report",
        "This report is generated on the user's machine. Nothing is uploaded.",
        "Redaction is best-effort, not a guarantee.",
        "",
        "generated      = %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
    ]
    for k in ("app_version", "frozen", "exe", "python", "bits", "os",
              "windows_build", "dpi", "scale", "screens", "hotkey",
              "hotkey_ok"):
        lines.append("%-14s = %s" % (k, info.get(k, "")))
    lines.append("%-14s = %s" % ("config", "save_dir=%s long=%s verbose=%s" % (
        info["save_dir"], info["long_enabled"], info["verbose"])))
    lines.append("%-14s = total_bytes=%d total_lines=%d truncated=%s"
                 % ("log", total_bytes, total_lines,
                    "yes" if total_bytes > LOG_TAIL_BYTES else "no"))
    stats = {}
    for key, needle in (("long_step", "long +"), ("long_pick", "long pick"),
                        ("long_end", "long shot end"), ("saved", "saved "),
                        ("copied", "copied "), ("hover", "hover cls="),
                        ("error", "error")):
        stats[key] = log_text.count(needle)
    lines.append("%-14s = %s" % ("log_stats", " ".join(
        "%s=%d" % (k, v) for k, v in stats.items())))
    last_err = ""
    for line in reversed(log_text.splitlines()):
        low = line.lower()
        if "error" in low or "traceback" in low or "exception" in low:
            last_err = line[:200]
            break
    lines.append("%-14s = %s" % ("last_error", last_err or "(none)"))
    crash = _newest_crash()
    lines.append("%-14s = %s" % ("crash_latest", crash or "(none)"))
    lines.append("%-14s = %d" % ("crash_count", len(_crash_files())))
    lines.append("%-14s = %s" % ("redaction", "on v1 title_ids=session-local"))
    # 真·漏网指标：还留着原始用户目录或本机账号名的行数。
    # 我们自己的 C://…//xxx 不算——那是脱敏后的正常形态。
    uname = (os.environ.get("USERNAME") or "").lower()
    residual = 0
    for line in log_text.splitlines():
        low = line.lower()
        if "\\users\\" in low or (len(uname) >= 3 and uname in low):
            residual += 1
    lines.append("%-14s = %d" % ("residual_paths", residual))
    try:
        lines.append("%-14s = %s" % ("log_sha1", hashlib.sha1(
            log_text.encode("utf-8", "replace")).hexdigest()[:16]))
    except Exception:
        pass
    return "\n".join(lines) + "\n"


def _diag_readme():
    return (
        "This diagnostic bundle was generated locally by SnipTool.\n"
        "Nothing is uploaded.\n"
        "\u672c\u6587\u4ef6\u7531\u672c\u673a\u751f\u6210\uff0c"
        "\u7a0b\u5e8f\u4e0d\u4f1a\u4e0a\u4f20\u4efb\u4f55\u5185\u5bb9\u3002\n"
        "\n"
        "report.txt   environment + log statistics\n"
        "snip.log     redacted log (window titles become #id, paths lose the user name)\n"
        "config.json  redacted copy\n"
        "crash/       crash dumps, if any\n"
        "\n"
        "Redaction is best-effort, not a guarantee.\n"
        "Please open report.txt and snip.log before sharing them publicly.\n"
        "\u8131\u654f\u662f\u5c3d\u529b\u800c\u4e3a\uff0c\u516c\u5f00\u524d"
        "\u8bf7\u81ea\u5df1\u770b\u4e00\u773c\u3002\n"
    )


def export_diagnostics(app):
    """生成诊断 zip。返回 (path, status)，status ∈ {"ok","fallback","fail"}。

    零网络、零上传；先写 .part 再原子替换，绝不留下半个 zip。
    """
    tail, total, nlines = _log_tail()
    head = _clean_historical(_log_head())      # 头部也要洗，别漏明文
    cleaned = _clean_historical(tail)
    if head:
        body = head + "\n--- truncated ---\n" + cleaned
    else:
        body = cleaned
    report = build_report(app, cleaned, total, nlines)
    cfg = dict(app.cfg)
    cfg["save_dir"] = _safe_path(app.save_dir, probe=True)
    cfg["_redacted"] = True
    cfg["_note"] = "save_dir: [N] = N hidden middle segments"
    name = "SnipTool-diag-%s.zip" % time.strftime("%Y%m%d-%H%M%S")

    for target in _desktop_candidates():
        if not _dir_writable(target):
            continue
        path = os.path.join(target, name)
        part = path + ".part"
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, 9) as z:
                z.writestr("report.txt", report)
                z.writestr("sysinfo.txt", _sysinfo_kv(app))
                z.writestr("README.txt", _diag_readme())
                z.writestr("snip.log", body)
                z.writestr("config.json",
                           json.dumps(cfg, ensure_ascii=False, indent=2))
                for n in _crash_files()[-3:]:
                    try:
                        with open(_data_path(n), "r", encoding="utf-8",
                                  errors="replace") as f:
                            z.writestr("crash/" + n, _redact(f.read()))
                    except OSError:
                        pass
            os.replace(part, path)
            return path, ("ok" if target != DATA_DIR else "fallback")
        except Exception:
            try:
                os.remove(part)
            except OSError:
                pass
            continue
    return "", "fail"


# ---------------------------------------------------------------- 常量
WM_DESTROY = 0x0002
WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1
WM_CLOSE = 0x0010
WM_PAINT = 0x000F
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_VSCROLL = 0x0115
WM_MOUSEWHEEL = 0x020A
MOUSEEVENTF_WHEEL = 0x0800
SB_LINEUP = 0
SB_LINEDOWN = 1
SB_THUMBPOSITION = 4
SB_THUMBTRACK = 5
SB_VERT = 1
SIF_RANGE = 0x0001
SIF_PAGE = 0x0002
SIF_POS = 0x0004
GWL_STYLE = -16
WS_VSCROLL = 0x00200000
WM_MOUSEMOVE = 0x0200
SMTO_ABORTIFHUNG = 0x0002
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_HOTKEY = 0x0312
WH_KEYBOARD_LL = 13
HC_ACTION = 0
LLKHF_UP = 0x80
WM_SETCURSOR = 0x0020

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
GWL_EXSTYLE = -20

SW_HIDE = 0
SW_SHOW = 5
SW_SHOWNOACTIVATE = 4

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_RETURN = 0x0D
VK_MBUTTON = 0x04
VK_UP = 0x26        # ↑
VK_DOWN = 0x28      # ↓
VK_LEFT = 0x25      # ←
VK_RIGHT = 0x27     # →
VK_M = 0x4D         # 选区界面里临时开关放大镜
VK_NEXT = 0x22      # PageDown
VK_PRIOR = 0x21     # PageUp
WHEEL_DELTA = 120
KEYEVENTF_KEYUP = 0x0002
MONITOR_DEFAULTTONEAREST = 2
VK_A = 0x41
VK_Q = 0x51
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_SHIFT = 0x10
VK_LWIN = 0x5B
VK_RWIN = 0x5C

SW_RESTORE = 9

# DWM 窗口属性
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14

PM_REMOVE = 0x0001
IDC_CROSS = 32515
IDC_ARROW = 32512

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1

CF_DIB = 8
GMEM_MOVEABLE = 0x0002
DIB_RGB_COLORS = 0
BI_RGB = 0

HWND_TOPMOST = -1
HWND_MESSAGE = -3
IDI_ARROW = 32512          # 标准箭头图标，托盘图标提取失败时的兜底

WM_COMMAND = 0x0111
WM_SYSCOMMAND = 0x0112
WM_RBUTTONUP = 0x0205
WM_LBUTTONDBLCLK = 0x0203
WM_APP = 0x8000
WM_TRAY = WM_APP + 1

user32.RegisterWindowMessageW.restype = wintypes.UINT
user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
WM_ALREADY_RUNNING = WM_APP + 2
WM_OPEN_SETTINGS = WM_APP + 3

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100

TRAY_ID = 1
CMD_SNIP = 101
CMD_FOLDER = 102
CMD_QUIT = 103
CMD_SETTINGS = 104

# 设置窗口
WS_OVERLAPPED = 0x00000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_BORDER = 0x00800000
WS_TABSTOP = 0x00010000
ES_AUTOHSCROLL = 0x0080
BS_PUSHBUTTON = 0x00000000
BS_DEFPUSHBUTTON = 0x00000001
SS_LEFT = 0x00000000
WM_SETFONT = 0x0030
WM_GETTEXT = 0x000D
WM_SETTEXT = 0x000C
WM_ERASEBKGND = 0x0014
WM_CTLCOLORSTATIC = 0x0138
WM_INITDIALOG = 0x0110
BN_CLICKED = 0
EN_CHANGE = 0x0300
SW_SHOWNORMAL = 1
SW_SHOWNA = 8
COLOR_BTNFACE = 15
DEFAULT_CHARSET = 1
FW_NORMAL = 400
CLEARTYPE_QUALITY = 5
BIF_RETURNONLYFSDIRS = 0x0001
BIF_EDITBOX = 0x0010
BIF_NEWDIALOGSTYLE = 0x0040

IDC_PATH = 1001
IDC_BROWSE = 1002
IDC_HOTKEY = 1003
IDC_OK = 1004
IDC_CANCEL = 1005
IDC_LBL_DIR = 1006
IDC_LBL_HK = 1007
IDC_HINT = 1008
IDC_LONG = 1009
IDC_LONG_HINT = 1010
IDC_DIAG = 1011
IDC_DIAG_EXPORT = 1012
IDC_DIAG_HINT = 1013
IDC_THEME = 1014
IDC_THEME_HINT = 1015

BS_AUTO3STATE = 0x00000006
BST_INDETERMINATE = 2

BM_SETCHECK = 0x00F1
BM_GETCHECK = 0x00F0
BST_UNCHECKED = 0
BST_CHECKED = 1
BS_AUTOCHECKBOX = 0x00000003

LRESULT = ctypes.c_ssize_t
ACCENT = (255, 77, 79)

# ---------------------------------------------------------------- 主题
# 原来这些颜色是写死的（深色）。现在按系统主题切换：系统浅色时用浅色 chrome，
# 深色时保持原来的观感。压暗强度两种主题都一样——它的作用是让选区亮起来。
THEMES = {
    "dark": {
        "chrome_bg": (28, 28, 30),
        "chrome_text": (240, 240, 242),
        "chrome_outline": (96, 96, 102),
        "btn_bg": (56, 56, 60),
        "btn_hover": (86, 86, 92),
        "btn_accent": (168, 42, 44),
        "btn_accent_hover": (200, 54, 56),
        "bar_bg": (28, 28, 30),
        "bar_text": (240, 240, 242),
        "bar_track": (62, 62, 68),
        "cancel_bg": (120, 40, 42),
        "cancel_hover": (200, 54, 56),
        "dim": 0.45,
    },
    "light": {
        "chrome_bg": (248, 248, 250),
        "chrome_text": (28, 28, 30),
        "chrome_outline": (188, 188, 196),
        "btn_bg": (228, 228, 233),
        "btn_hover": (206, 206, 214),
        "btn_accent": (214, 58, 60),
        "btn_accent_hover": (232, 82, 84),
        "bar_bg": (248, 248, 250),
        "bar_text": (28, 28, 30),
        "bar_track": (206, 206, 212),
        "cancel_bg": (196, 60, 62),
        "cancel_hover": (226, 84, 86),
        "dim": 0.45,
    },
}


def system_dark_mode():
    """Windows 是否处于深色主题（AppsUseLightTheme=0 即深色）。读不到按浅色。"""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion"
                            r"\Themes\Personalize") as k:
            v, _t = winreg.QueryValueEx(k, "AppsUseLightTheme")
            return int(v) == 0
    except Exception:
        return False


def resolve_theme(cfg=None):
    """配置项 theme：auto（默认，跟随系统）/ light / dark。"""
    v = "auto"
    try:
        v = str((cfg or {}).get("theme", "auto")).strip().lower()
    except Exception:
        v = "auto"
    if v in ("light", "dark"):
        return v
    return "dark" if system_dark_mode() else "light"



# ---------------------------------------------------------------- 结构体
class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class SCROLLINFO(ctypes.Structure):
    """GetScrollInfo / SetScrollInfo 用的结构体。

    注意：这个结构体**必须**存在——曾经漏了它，`pos()` 里 `SCROLLINFO()` 抛
    NameError 被 except 吞掉，滚动条真值路径（位移真值优先 + 绝对定位 + 进度条）
    在生产里从未真正生效，引擎一直在走「标定 + 校验」回退。现在补上，并由
    tests/offline/verify_phase2.py 用真实控件验证。
    """
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("fMask", wintypes.UINT),
        ("nMin", ctypes.c_int),
        ("nMax", ctypes.c_int),
        ("nPage", wintypes.UINT),
        ("nPos", ctypes.c_int),
        ("nTrackPos", ctypes.c_int),
    ]


user32.GetScrollInfo.argtypes = [wintypes.HWND, ctypes.c_int,
                                 ctypes.POINTER(SCROLLINFO)]
user32.GetScrollInfo.restype = wintypes.BOOL
user32.SetScrollInfo.argtypes = [wintypes.HWND, ctypes.c_int,
                                 ctypes.POINTER(SCROLLINFO), wintypes.BOOL]
user32.SetScrollInfo.restype = ctypes.c_int


class MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", POINT),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class WNDCLASSEX(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class BROWSEINFOW(ctypes.Structure):
    _fields_ = [
        ("hwndOwner", wintypes.HWND),
        ("pidlRoot", ctypes.c_void_p),
        # 这里必须是 POINTER(c_wchar) 而不是 LPWSTR(c_wchar_p)：
        # 后者赋值 create_unicode_buffer 会抛 "incompatible types ... array"，
        # 之前点“浏览…”就是被这个异常吞掉，界面毫无反应。
        ("pszDisplayName", ctypes.POINTER(ctypes.c_wchar)),
        ("lpszTitle", wintypes.LPCWSTR),
        ("ulFlags", wintypes.UINT),
        ("lpfn", ctypes.c_void_p),
        ("lParam", wintypes.LPARAM),
        ("iImage", ctypes.c_int),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


# ---------------------------------------------------------------- API 签名
user32.DefWindowProcW.restype = LRESULT
user32.DefWindowProcW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
    wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
]
user32.GetMessageW.restype = wintypes.BOOL
user32.PeekMessageW.restype = wintypes.BOOL
user32.RegisterHotKey.restype = wintypes.BOOL
user32.LoadCursorW.restype = wintypes.HANDLE
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.SetCursor.restype = wintypes.HANDLE
user32.SetCursor.argtypes = [wintypes.HANDLE]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetFocus.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetTimer.restype = wintypes.UINT
user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.EmptyClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.SetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]

shell32.Shell_NotifyIconW.restype = wintypes.BOOL
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.ExtractIconExW.restype = wintypes.UINT
shell32.ExtractIconExW.argtypes = [
    wintypes.LPCWSTR, ctypes.c_int,
    ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.HICON), wintypes.UINT,
]
user32.LoadIconW.restype = wintypes.HICON
user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.restype = wintypes.BOOL
user32.AppendMenuW.argtypes = [
    wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR
]
user32.TrackPopupMenu.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [
    wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
]
user32.DestroyMenu.restype = wintypes.BOOL
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.SetMenuDefaultItem.restype = wintypes.BOOL
user32.SetMenuDefaultItem.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.UINT]
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
# 这几个必须显式声明：不声明时 ctypes 把参数当 32 位有符号 int，
# 滚轮增量 -120 换算成 0xFFFFFF88 会直接 OverflowError（还被 except 吞掉），
# 表现就是「指令发了但窗口一动不动」。
user32.SendMessageTimeoutW.restype = LRESULT
user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
]
user32.SetCursorPos.restype = wintypes.BOOL
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.mouse_event.restype = None
user32.mouse_event.argtypes = [
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    ctypes.c_size_t,
]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [POINT]
user32.PostMessageW.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.FindWindowW.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]

user32.UnregisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetKeyState.restype = ctypes.c_short
user32.GetKeyState.argtypes = [ctypes.c_int]
kernel32.GetUserDefaultUILanguage.restype = wintypes.WORD
kernel32.GetUserDefaultUILanguage.argtypes = []
user32.SendMessageW.restype = LRESULT
user32.SendMessageW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
]
user32.GetDlgItem.restype = wintypes.HWND
user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowTextW.restype = wintypes.BOOL
user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [
    wintypes.HWND, wintypes.LPWSTR, ctypes.c_int
]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.EnableWindow.restype = wintypes.BOOL
user32.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
user32.SetWindowPos.restype = wintypes.BOOL
user32.GetSystemMetrics.restype = ctypes.c_int
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.AdjustWindowRect.restype = wintypes.BOOL
user32.AdjustWindowRect.argtypes = [
    ctypes.POINTER(wintypes.RECT), wintypes.DWORD, wintypes.BOOL
]

# --- 窗口枚举 / 命中测试 / 位置 ---
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.restype = wintypes.BOOL
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsIconic.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetForegroundWindow.argtypes = []
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int,
                              wintypes.WPARAM, wintypes.LPARAM)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC,
                                     wintypes.HINSTANCE, wintypes.DWORD]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int,
                                  wintypes.WPARAM, wintypes.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]


class KeyHook(object):
    """长截图期间装低级键盘钩子，吞掉方向键/Enter/Esc。

    目的：在聊天类应用 / 浏览器输入框里截图时，↑ 不会调出历史消息、
    Enter 不会把输入框内容发出去。钩子回调只做「记事件 + 返回 1」，
    绝不抓帧/拼接，避免拖慢全局键盘。
    """
    CAPTURE = frozenset((0x26, 0x28, 0x21, 0x22, 0x0D, 0x1B))  # ↑↓ PgUp/PgDn Enter Esc

    def __init__(self):
        self.hook = None
        self.pressed = set()      # 当前按着的键
        self.events = []          # 待消费的按下事件
        self._cb = HOOKPROC(self._proc)   # 必须持有引用，否则被 GC 卸载后崩溃

    def _proc(self, code, wparam, lparam):
        try:
            if code == HC_ACTION:
                st = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT))[0]
                vk = st.vkCode
                if vk in self.CAPTURE:
                    if wparam in (WM_KEYDOWN, 0x0104):   # WM_KEYDOWN / SYSKEYDOWN
                        if vk not in self.pressed:
                            self.pressed.add(vk)
                            self.events.append(vk)
                        return 1                        # 吞掉：App 收不到
                    if wparam in (WM_KEYUP, 0x0105):
                        self.pressed.discard(vk)
                        return 1
        except Exception:
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def install(self):
        if self.hook is None:
            self.hook = user32.SetWindowsHookExW(
                WH_KEYBOARD_LL, self._cb, kernel32.GetModuleHandleW(None), 0)
            log("keyboard hook installed=%s" % bool(self.hook))

    def uninstall(self):
        if self.hook is not None:
            user32.UnhookWindowsHookEx(self.hook)
            self.hook = None
            log("keyboard hook removed")

    def take(self, vk):
        """消费一次按下事件；返回 True 表示这次确实按下了。"""
        if vk in self.events:
            self.events.remove(vk)
            return True
        return False


WH_CBT = 5
HCBT_ACTIVATE = 5


def run_watching_dialogs(fn):
    """执行 fn，返回 (结果, 过程中是否真的出现过 #32770 对话框)。

    “用户点了取消”和“对话框根本没弹出来”都会得到 None，只能靠这个标志
    区分，才敢决定要不要换一种样式重试（否则点取消会立刻又弹一个）。
    """
    seen = []
    hhook = [None]

    def proc(code, wparam, lparam):
        if code == HCBT_ACTIVATE:
            buf = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wparam, buf, 64)
            if buf.value == "#32770":
                seen.append(True)
        return user32.CallNextHookEx(hhook[0], code, wparam, lparam)

    cb = HOOKPROC(proc)          # 必须持有引用，否则回调被回收会崩
    try:
        hhook[0] = user32.SetWindowsHookExW(
            WH_CBT, cb, None, kernel32.GetCurrentThreadId())
    except Exception:
        log("cbt hook failed:\n" + traceback.format_exc())
    try:
        return fn(), bool(seen)
    finally:
        if hhook[0]:
            user32.UnhookWindowsHookEx(hhook[0])


user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.WindowFromPoint.argtypes = [POINT]
user32.keybd_event.restype = None
user32.keybd_event.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, wintypes.UINT,
                               ctypes.c_size_t]

if dwmapi:
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long
    dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
    ]

gdi32.CreateFontW.restype = wintypes.HANDLE
gdi32.CreateFontW.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.LPCWSTR,
]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]

shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
shell32.SHGetPathFromIDListW.restype = wintypes.BOOL
shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wintypes.LPWSTR]
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                             ctypes.POINTER(wintypes.RECT), wintypes.UINT]
gdi32.GetTextExtentPoint32W.argtypes = [wintypes.HDC, wintypes.LPCWSTR,
                                        ctypes.c_int,
                                        ctypes.POINTER(wintypes.SIZE)]
gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
DT_SINGLELINE = 0x0020
DT_VCENTER = 0x0004
DT_LEFT = 0x0000
TRANSPARENT_BK = 1
gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                            wintypes.HBRUSH]
gdi32.CreateRectRgn.restype = wintypes.HRGN
gdi32.CreateRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int]
gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int]
gdi32.CombineRgn.restype = ctypes.c_int
gdi32.CombineRgn.argtypes = [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN,
                             ctypes.c_int]
user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF,
                                             ctypes.c_ubyte, wintypes.DWORD]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
gdi32.GetDIBits.restype = ctypes.c_int
gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
]
SRCCOPY = 0x00CC0020
RGN_OR = 2
RGN_DIFF = 4
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
LWA_ALPHA = 0x00000002
DIB_RGB_COLORS = 0

kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]

ERROR_ALREADY_EXISTS = 183


def acquire_single_instance():
    """已有实例在跑时返回 None，避免重复注册热键。"""
    h = kernel32.CreateMutexW(None, False, "SnipToolSingleInstanceMutex")
    if not h:
        return True
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        return None
    return h


def force_foreground(hwnd):
    """把目标窗口切到前台 —— 用户自己的键盘（PgDn / 方向键）才能滚得动。"""
    try:
        if user32.GetForegroundWindow() == hwnd:
            return True
        cur = kernel32.GetCurrentThreadId()
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        attached = False
        if tid and tid != cur:
            attached = bool(user32.AttachThreadInput(cur, tid, True))
        user32.SetForegroundWindow(hwnd)
        if attached:
            user32.AttachThreadInput(cur, tid, False)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False


def set_dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass


def primary_dpi():
    """主显示器的 DPI。进程是 per-monitor DPI aware，坐标都是物理像素，
    所以布局必须自己按 DPI 换算——Windows 不会替我们缩放。"""
    try:
        hmon = user32.MonitorFromPoint(POINT(0, 0), MONITOR_DEFAULTTONEAREST)
        dpi = ctypes.c_uint(0)
        hr = ctypes.windll.shcore.GetDpiForMonitor(
            hmon, 0, ctypes.byref(dpi), ctypes.byref(ctypes.c_uint(0)))
        if hr == 0 and dpi.value:
            return int(dpi.value)
    except Exception:
        pass
    try:
        return int(user32.GetDpiForSystem())
    except Exception:
        return 96


def work_area():
    """主显示器工作区 (x, y, w, h)：任务栏之外的可用区域。"""
    try:
        r = wintypes.RECT()
        if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(r), 0):
            return (int(r.left), int(r.top),
                    int(r.right - r.left), int(r.bottom - r.top))
    except Exception:
        pass
    try:
        return (0, 0, int(user32.GetSystemMetrics(SM_CXSCREEN)),
                int(user32.GetSystemMetrics(SM_CYSCREEN)))
    except Exception:
        return (0, 0, 1920, 1080)


def _settings_layout_k(k, work_w=1920, work_h=1040):
    """按缩放系数 k 排一次布局，返回 (客户区宽, 客户区高, {控件 id: (x,y,w,h)})。"""
    def px(v):
        return int(round(v * k))

    pad = px(24)
    cw = px(480)
    # 窄屏兜底：不能超过工作区，但至少要放得下「浏览…」按钮和一行标签
    cw = min(cw, max(px(380), int(work_w) - px(32)))
    inner = cw - pad * 2

    rects = {}
    y = px(20)

    # 保存位置：标签一行，输入框 + 浏览按钮同一行
    rects[IDC_LBL_DIR] = (pad, y, inner, px(20))
    y += px(24)
    btn_w = px(84)
    path_w = max(px(120), inner - btn_w - px(12))
    rects[IDC_PATH] = (pad, y, path_w, px(26))
    rects[IDC_BROWSE] = (pad + path_w + px(12), y, btn_w, px(26))
    y += px(26) + px(22)

    # 快捷键：标签 + 按钮 + 一句提示同一行，省掉三行只放一个按钮的浪费
    hk_w = px(150)
    rects[IDC_LBL_HK] = (pad, y + px(5), px(92), px(20))
    rects[IDC_HOTKEY] = (pad + px(96), y, hk_w, px(30))
    rects[IDC_HINT] = (pad + px(96) + hk_w + px(10), y + px(5),
                       max(px(60), inner - px(96) - hk_w - px(10)), px(20))
    y += px(30) + px(16)

    # 长截图开关（说明已并进标题，不再单独占一行）
    rects[IDC_LONG] = (pad, y, inner, px(24))
    y += px(24) + px(6)

    # 主题（三态：勾选=深色 / 未勾=浅色 / 半选=跟随系统）
    rects[IDC_THEME] = (pad, y, inner, px(24))
    y += px(24) + px(10)

    # 诊断：复选框与「导出」按钮同一行
    export_w = px(120)
    rects[IDC_DIAG] = (pad, y, max(px(160), inner - export_w - px(12)), px(22))
    rects[IDC_DIAG_EXPORT] = (cw - pad - export_w, y - px(2), export_w, px(26))
    y += px(22) + px(2)
    rects[IDC_DIAG_HINT] = (pad + px(18), y, inner - px(18), px(40))
    y += px(40) + px(16)

    # 底部按钮：确定在左、取消在右
    ok_w, cancel_w, bh = px(88), px(84), px(30)
    rects[IDC_OK] = (cw - pad - cancel_w - px(10) - ok_w, y, ok_w, bh)
    rects[IDC_CANCEL] = (cw - pad - cancel_w, y, cancel_w, bh)
    y += bh + px(22)

    return cw, y, rects


def settings_scale(dpi=96, work_w=1920, work_h=1040):
    """实际采用的缩放系数。

    先按 DPI 算；放不进工作区就**整体等比缩小**（宁可字小一点，也不要把
    「确定 / 取消」挤到屏幕外面去）。下限 0.8，再小就认了——那种屏幕本来就
    没法正常用。
    """
    k = max(1.0, float(dpi) / 96.0)
    while k > 0.8:
        cw, ch, _r = _settings_layout_k(k, work_w, work_h)
        if cw <= work_w - 16 and ch <= work_h - 16:
            break
        k *= 0.92
    return k


def settings_layout(dpi=96, work_w=1920, work_h=1040):
    """设置对话框的布局（纯函数，按 DPI 缩放）。

    返回 (客户区宽, 客户区高, {控件 id: (x, y, w, h)})。

    做成纯函数的原因：125%/150% 缩放没法在本机「实测」（改系统显示设置太侵入），
    但布局本身可以按 dpi 精确验证——所有控件必须落在客户区内、同行控件不重叠、
    对话框必须放得进工作区。真机预览用 open_settings(dpi=144) 强制渲染。

    控件纵向排布，内容决定高度（原来写死 392，缩放后文字会溢出）。
    """
    k = settings_scale(dpi, work_w, work_h)
    return _settings_layout_k(k, work_w, work_h)


_FONT_CACHE = {}


def _font_fit(draw, text, max_w, sizes=(14, 13, 12, 11, 10)):
    """窄窗口下自动缩字号，避免提示文字被截断。"""
    for size in sizes:
        f = _font(size)
        try:
            if draw.textbbox((0, 0), text, font=f)[2] <= max_w:
                return f
        except Exception:
            return f
    return _font(sizes[-1])


def _font(size):
    """字体对象缓存 —— 每次渲染都加载 ttc 会明显拖慢帧率。"""
    hit = _FONT_CACHE.get(size)
    if hit is not None:
        return hit
    font = None
    for p in (
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\segoeui.ttf",
    ):
        try:
            font = ImageFont.truetype(p, size)
            break
        except Exception:
            continue
    if font is None:
        try:
            font = ImageFont.load_default(size=size)
        except Exception:
            font = ImageFont.load_default()
    _FONT_CACHE[size] = font
    return font


def copy_image_to_clipboard(img):
    """把 PIL 图片以 CF_DIB 写入剪贴板，可直接 Ctrl+V 粘贴。"""
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "BMP")
    dib = buf.getvalue()[14:]
    buf.close()

    if not user32.OpenClipboard(None):
        log("OpenClipboard failed")
        return False
    try:
        user32.EmptyClipboard()
        h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(dib))
        if not h:
            log("GlobalAlloc failed")
            return False
        p = kernel32.GlobalLock(h)
        if not p:
            log("GlobalLock failed")
            return False
        ctypes.memmove(p, dib, len(dib))
        kernel32.GlobalUnlock(h)
        if not user32.SetClipboardData(CF_DIB, h):
            log("SetClipboardData failed")
            return False
        return True
    except Exception:
        log(traceback.format_exc())
        return False
    finally:
        user32.CloseClipboard()


# ---------------------------------------------------------------- 窗口识别
# 这些窗口不参与「悬停选中」：自己的窗、桌面、任务栏、系统浮层
_SKIP_CLASSES = {
    "SnipToolWindowClass", "SnipToolSettingsClass",
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
    "NotifyIconOverflowWindow", "TaskListThumbnailWnd", "ForegroundStaging",
    "MultitaskingViewFrame", "ApplicationManager_DesktopShellWindow",
    "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow",
}


def _win_rect(hwnd):
    """窗口可见外框（DWM 值更准，能排除 Win10 那圈透明阴影）。"""
    rect = wintypes.RECT()
    if dwmapi:
        hr = dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(rect), ctypes.sizeof(rect))
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return (rect.left, rect.top, rect.right, rect.bottom)
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return (rect.left, rect.top, rect.right, rect.bottom)
    return None


def _win_class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    n = user32.GetClassNameW(hwnd, buf, 256)
    return buf.value if n else ""


def _win_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 2)
    user32.GetWindowTextW(hwnd, buf, n + 2)
    return buf.value.strip()


def _is_cloaked(hwnd):
    """UWP / 已隐藏的「幽灵窗口」——桌面上看不见，但会被枚举到。"""
    if not dwmapi:
        return False
    val = wintypes.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(
        hwnd, DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    return hr == 0 and val.value != 0


def monitor_rect_at(px, py):
    """光标所在显示器的整屏矩形（桌面/无窗口时兜底用）。"""
    try:
        hmon = user32.MonitorFromPoint(POINT(px, py), MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            return None
        r = mi.rcMonitor
        if r.right > r.left and r.bottom > r.top:
            return (r.left, r.top, r.right, r.bottom)
    except Exception:
        pass
    return None


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT), ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_ubyte * 32)]


# 图层窗口 -> 它的缓存 DC。系统重绘（移动、重新显示、区域变化）时，
# WndProc 从缓存 DC 整块贴回去，这样内容永远不会被擦掉。
_LAYER_STATE = {}



def _layer_wndproc(hwnd, msg, wparam, lparam):
    if msg == WM_NCHITTEST:
        # 鼠标穿透的唯一正确做法：返回 HTTRANSPARENT，Windows 会把鼠标消息
        # 交给下面的窗口。注意 WS_EX_TRANSPARENT 只管绘制顺序，不管命中测试，
        # 单靠它挡不住鼠标——这是踩过的坑。
        return HTTRANSPARENT
    if msg == WM_PAINT:
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        st = _LAYER_STATE.get(hwnd)
        if st:
            if st.get("draw"):
                # 用 GDI 直接画（红框环 + 手柄）：不生成位图，尺寸每帧变也不怕
                try:
                    st["draw"](hdc)
                except Exception:
                    pass
            elif st.get("dc"):
                w, h = st["size"]
                gdi32.BitBlt(hdc, 0, 0, w, h, st["dc"], 0, 0, SRCCOPY)
        user32.EndPaint(hwnd, ctypes.byref(ps))
        return 0
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

# 回调对象必须一直持有引用：RegisterClassExW 只存了指针，临时对象被回收
# 之后类里就是悬空指针，窗口一创建就会崩。
_LAYER_WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
    wintypes.LPARAM)(_layer_wndproc)

def _emergency_clear_layers():
    """进程级兜底：不管因为什么要退出，先把图层窗口全部销毁。

    整屏不透明层一旦留在桌面上，鼠标点击会被它吃掉——用户就只能开任务
    管理器了。所以任何退出路径（异常、正常退出）都必须先走这里。
    """
    for h in list(_OWN_HWNDS):
        try:
            if user32.IsWindow(h):
                user32.DestroyWindow(h)
        except Exception:
            pass
    _OWN_HWNDS.clear()
    _LAYER_STATE.clear()


# 选区界面自己的分层窗口（明亮层/压暗层/装饰窗/输入窗）。命中测试必须跳过
# 它们，否则悬停高亮会一直选中我们自己的层，而不是用户想截的那个窗口。
_OWN_HWNDS = set()


def hit_test_window(px, py):
    """按 Z 序找鼠标点下最上层的可见窗口，返回 (hwnd, rect, title, cls)。

    找不到窗口（桌面、任务栏空白处）时退回「光标所在显示器整屏」，
    这样桌面上也有高亮，用户能看出会截到哪块。
    """
    found = []

    def _cb(hwnd, _lp):
        try:
            if hwnd in _OWN_HWNDS:
                return True
            cls = _win_class(hwnd)
            if cls in _SKIP_CLASSES:
                return True
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            if _is_cloaked(hwnd):
                return True
            if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TRANSPARENT:
                return True
            rc = _win_rect(hwnd)
            if not rc:
                return True
            x1, y1, x2, y2 = rc
            if x2 - x1 < 40 or y2 - y1 < 40:
                return True
            if not (x1 <= px < x2 and y1 <= py < y2):
                return True
            found.append((hwnd, rc, _win_title(hwnd), cls))
            return False
        except Exception:
            return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    if found:
        return found[0]
    rc = monitor_rect_at(px, py)
    if rc:
        return (None, rc, "", "__screen__")
    return None


# ---------------------------------------------------------------- 长截图拼接
def grab_rect_gdi(x, y, w, h):
    """只抓屏幕上的一块矩形（GDI BitBlt），返回 RGB Image，失败返回 None。

    长截图对帧率很敏感：全屏 ImageGrab 一帧约 34ms，再加等待只有 8fps，
    滚轮快一点一帧就滚过大半屏，拼接必然断。BitBlt 只拷需要的那块，
    实测能到 20fps 以上，快速滚动时才接得住。
    """
    hdc_screen = None
    dc = None
    bmp = None
    old = None
    try:
        hdc_screen = user32.GetDC(None)
        if not hdc_screen:
            return None
        dc = gdi32.CreateCompatibleDC(hdc_screen)
        bmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
        if not dc or not bmp:
            return None
        old = gdi32.SelectObject(dc, bmp)
        if not gdi32.BitBlt(dc, 0, 0, w, h, hdc_screen, x, y, SRCCOPY):
            return None
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h        # 负数 = 自上而下，和屏幕顺序一致
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(dc, bmp, 0, h, buf, ctypes.byref(bmi),
                               DIB_RGB_COLORS):
            return None
        return Image.frombytes("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    except Exception:
        return None
    finally:
        try:
            if dc and old:
                gdi32.SelectObject(dc, old)
            if bmp:
                gdi32.DeleteObject(bmp)
            if dc:
                gdi32.DeleteDC(dc)
            if hdc_screen:
                user32.ReleaseDC(None, hdc_screen)
        except Exception:
            pass


def _row_sigs(img, x0, x1):
    """逐行取签名（避开左右两侧的滚动条/边栏）。"""
    w, h = img.size
    x0 = max(0, min(x0, w - 1))
    x1 = max(x0 + 1, min(x1, w))
    data = img.crop((x0, 0, x1, h)).tobytes()
    stride = (x1 - x0) * 3
    mv = memoryview(data)
    return [hash(mv[i * stride:(i + 1) * stride]) for i in range(h)]


def find_scroll_shift(sig_a, sig_b, min_shift=4, max_ratio=0.94,
                      bottom=0, stats=None):
    """算出两帧之间内容上移了多少行（正向 = 向下滚动）。

    做法：逐行签名投票。A 的第 y 行若等于 B 的第 v 行，则候选位移 d = y - v
    得一票；真实位移会拿到压倒性票数。这样对「顶部有固定栏」「光标闪烁」
    这类干扰都不敏感，也不需要事先知道滚动步长。

    min_shift 默认 4 而不是 12：高精度滚轮、平滑滚动、方向键微调一次可能
    只挪几个像素，门槛太高就会出现「滚了但完全不拼」。
    max_ratio 允许位移到窗口高度的 94%，滚得快时重叠很少也尽量接上，
    而不是直接判 0 丢掉（丢了就再也对不上了）。
    bottom 是底部固定栏高度（状态栏等），复核时必须排除，否则正确位移会
    被这些「永远不动」的行拉低匹配率而误判为失败。
    stats 传入 dict 时会填入诊断信息，便于日志定位「为什么没拼上」。
    """
    h = len(sig_a)
    if h != len(sig_b) or h < 120:
        if stats is not None:
            stats["why"] = "size"
        return 0
    upper = max(min_shift, min(h - min_shift, int(h * max_ratio)))
    pos_b = {}
    for y in range(h):
        pos_b.setdefault(sig_b[y], []).append(y)

    votes = {}
    samples = 0
    for y_a in range(0, h, 3):
        cands = pos_b.get(sig_a[y_a])
        if not cands or len(cands) > 40:   # 太常见的内容判为歧义，跳过
            continue
        samples += 1
        for v in cands:
            d = y_a - v
            if min_shift <= d <= upper:
                votes[d] = votes.get(d, 0) + 1
    if stats is not None:
        stats["samples"] = samples
        stats["cand"] = len(votes)
    if not votes or samples < 8:
        if stats is not None:
            stats["why"] = "no-votes"
        return 0

    # 票数优先，同票取较小位移（更保守，宁可少拼不可错拼）
    best_d, best_v = max(votes.items(), key=lambda kv: (kv[1], -kv[0]))
    # 小位移更容易撞车（相邻文字行本来就相似），要求更高票占比
    need = 0.45 if best_d < 16 else 0.25
    if best_v < max(5, int(samples * need)):
        if stats is not None:
            stats["why"] = "weak-votes"
            stats["best"] = (best_d, best_v)
        return 0

    # 抽样复核：B 的第 y 行应当等于 A 的第 y+d 行。
    # 采样范围按「重叠区」的比例取（而不是整窗比例）：位移大时重叠区很小，
    # 若还按整窗取点会落到重叠区之外，把正确位移判成错误。
    overlap = h - best_d
    lo = max(1, int(overlap * 0.20))
    hi = max(lo + 1, int(overlap * 0.92) - max(0, min(bottom, h // 3)))
    if hi - lo < 8:
        lo = max(1, hi - 8)
    # 复核优先挑「整段里只出现过一次」的行：空白行、分隔线这类重复行对
    # 任何位移都成立，拿它们投票会锁死在一个假位移上（整屏留白时最明显）。
    cnt = {}
    for s in sig_a:
        cnt[s] = cnt.get(s, 0) + 1
    uniq = [y for y in range(lo, hi) if cnt.get(sig_a[y], 0) == 1]
    if len(uniq) >= 8:
        if len(uniq) > 24:
            uniq = uniq[::len(uniq) // 24][:24]
        ys = uniq
    else:
        step = max(1, (hi - lo) // 16)
        ys = list(range(lo, hi, step))
    ok = tot = 0
    for y in ys:
        if y + best_d >= h:
            continue
        tot += 1
        if sig_a[y + best_d] == sig_b[y]:
            ok += 1
    ratio = (ok * 100 // tot) if tot else 0
    if stats is not None:
        stats["best"] = (best_d, best_v)
        stats["verify"] = ratio
    # 重叠区越小抽样越不可靠，门槛相应放宽
    need_ratio = 62 if overlap < h * 0.35 else 72
    if tot and ratio < need_ratio:
        if stats is not None:
            stats["why"] = "verify"
        return 0
    return best_d


def refine_shift(img_a, img_b, d, bottom=0, top=0, x0=6, x1=None):
    """投票是整行哈希比出来的，可能差 1-2 行；这里用像素差在附近微调。

    滚动位移差 1 行，拼出来就是一条重复或缺失的细缝，所以值得多花 2ms。
    只在中间带采样（那里通常是正文，特征最明显），逐像素比整行，避免
    大片留白行给出「好几个位移都是 0 差异」的假平局。
    top 是顶部固定栏高度：那一块两帧永远一样，采样落进去等于白比。
    x0..x1 是实际滚动区的横向范围；识别范围与最终输出范围可以不同。
    """
    if d < 2:
        return d
    w, h = img_a.size
    if w < 64 or h < 160:
        return d
    if x1 is None:
        x1 = max(40, w - 26)         # 右侧让开滚动条
    x0 = max(0, min(x0, w - 2))
    x1 = max(x0 + 1, min(x1, w))
    hi = h - max(0, min(bottom, h // 3))
    best_d, best = d, None
    for cand in (d - 3, d - 2, d - 1, d, d + 1, d + 2, d + 3):
        if cand < 2 or cand >= hi - 4:
            continue
        # 采样点按重叠区比例取，大位移时不会跑到重叠区外面
        overlap = hi - cand
        y0 = max(8, int(overlap * 0.15), top + 4)
        y1 = max(y0 + 4, int(overlap * 0.90))
        step = max(6, (y1 - y0) // 9)
        ys = list(range(y0, y1, step))[:10]
        if not ys:
            continue
        tot = 0.0
        for y in ys:
            ra = img_a.crop((x0, y + cand, x1, y + cand + 1))
            rb = img_b.crop((x0, y, x1, y + 1))
            tot += ImageStat.Stat(ImageChops.difference(ra, rb)).mean[0]
        score = tot / len(ys)
        if best is None or score < best - 0.02:
            best, best_d = score, cand
    return best_d


def _row_motion(a, b, x0=0, x1=None):
    """逐行的平均像素差（0-255）：0 = 这行两帧一模一样。

    用像素差而不是行哈希，是为了容忍输入框光标闪烁、进度条微动这类
    小动画——哈希差一个像素就整行对不上，固定栏就永远测不出来。
    x0..x1 限定只统计「真正在滚动的那一栏」：多栏窗口（左导航/中内容/右详情）
    的静态侧栏若参与平均，会把滚动区顶部的正文误判成固定栏，导致每段都
    少贴一段、长图出现断层。
    """
    w, h = a.size
    if x1 is None or x1 <= x0 or x1 > w:
        x1 = w
    if x1 - x0 < 60:
        x0, x1 = 0, w
    a2 = a if (x0 == 0 and x1 == w) else a.crop((x0, 0, x1, h))
    b2 = b if (x0 == 0 and x1 == w) else b.crop((x0, 0, x1, h))
    d = ImageChops.difference(a2, b2).convert("L").resize((1, h), _BOX)
    return d.tobytes()


def static_bottom(a, b, max_rows, thr=3, x0=0, x1=None):
    """底部固定栏的高度（状态栏、输入框这类不跟着滚动）。

    判据：两帧在同一位置逐像素相同的行一定是没动的静态区域 —— 滚动过的
    内容不可能停在原地。从下往上一碰到「连续在动」就停。

    这里用逐行哈希而不是灰度平均差：记事本这类窗口每行只差一个行号，
    滚动后一行平均只变 1~3 个灰度，和静态状态栏分不开——检测会一路数到
    扫描上限，触发「整片没动」的保险返回 0，状态栏就被当成正文逐段贴进
    长图（同时状态栏遮住的那几十行正文哪一段都拍不到，行号开始跳号）。
    哈希只差一个像素就算变了，能明确分开两者。

    容错：状态栏里可能有闪烁的光标/进度点，允许 1~2 行波动；连续 3 行
    都在变才认定「这是正文」，避免被单个动画元素提前打断。
    """
    h = a.size[1]
    if h != b.size[1] or max_rows <= 0:
        return 0
    sa = _row_sigs(a, x0, x1)
    sb = _row_sigs(b, x0, x1)
    limit = min(max_rows, h - 40)
    n = 0
    streak = 0
    for y in range(h - 1, h - limit - 1, -1):
        if sa[y] != sb[y]:
            streak += 1
            if streak >= 3:
                break
        else:
            streak = 0
            n = h - y
    if n >= limit:
        # 一路数到扫描上限都没碰到边界：这一片根本没动（页面到底/大片留白），
        # 数出来的不可信，放弃，否则会把正文当成固定栏裁掉
        return 0
    return n if n >= 12 else 0


def static_top(a, b, max_rows, thr=10, x0=0, x1=None):
    """顶部固定栏的高度（标题栏 / 标签栏 / 地址栏这一条永远不动）。

    向上拼接时新内容是从固定栏下面长出来的，不知道这条有多高，就会把
    标题栏当成正文重复贴进长图。

    这里用「逐行哈希」而不是像素平均差：像自测页那种每行只差一个行号的
    内容，滚动后一行也只变几个像素，平均差小到跟工具栏区分不开——检测会
    把整屏判成静止。哈希只差一个像素就算「变了」，能明确分开两者。

    工具栏里会有会动的小图标/角标，所以允许前 6 行「有变化」而不中断；
    真正进入正文后几乎每行都在变，很快超过容忍度就停。宁可少排除几像素
    也不多排除：多排会把正文切掉，少排只是重复一条工具栏。
    """
    h = a.size[1]
    if h != b.size[1] or max_rows <= 0:
        return 0
    limit = min(max_rows, h - 40)
    sa = _row_sigs(a, x0, x1)
    sb = _row_sigs(b, x0, x1)
    n = 0
    bad = 0
    run = 0
    cut = None
    for y in range(limit):
        if sa[y] != sb[y]:
            bad += 1
            run += 1
            if bad > 6:
                # 回到这段「连续在变」的起点：容忍的几行动画不能算进正文
                cut = y - run + 1
                break
        else:
            run = 0
        n = y + 1
    if cut is not None:
        n = cut
    if n >= limit or n < 12:
        return 0
    # 校验：下面确实是一块「在变」的内容，否则可能整屏没滚，别乱裁
    moved = sum(1 for y in range(n, min(h, n + 60)) if sa[y] != sb[y])
    if moved < 15:
        return 0
    return n


# 这些进程里一律不发模拟输入：轮询/注入在带反作弊的对局里会被当成外挂。
# 只认进程名关键字，命中就退回「不支持」，宁可少支持几个窗口。
GAME_HINTS = ("league of legends", "leagueclient", "riotclient", "valorant",
              "csgo", "cs2", "dota2", "tslgame", "pubg", "apex", "overwatch",
              "genshin", "starrail", "crossfire", "arena breakout",
              "delta force", "ace-guard", "tenprotect", "anticheat")


def _class_name(hwnd):
    try:
        buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, buf, 128)
        return buf.value
    except Exception:
        return ""


# 这些窗口自己画自己滚，样式里即使带 WS_VSCROLL 也不吃 WM_VSCROLL
# （Chrome 的 render host 就挂着 WS_VSCROLL 装样子），直接走滚轮通道
SELF_DRAWN = ("chrome_widgetwin", "chrome_renderwidgethost", "ceftopwindow",
              "mozilla", "internet explorer_server", "qt5", "qt6")


def _self_drawn(hwnd):
    low = _class_name(hwnd).lower()
    return any(low.startswith(k) or k in low for k in SELF_DRAWN)


def _proc_path(hwnd):
    """窗口所属进程的 exe 全路径（拿不到就返回空串）。"""
    try:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)   # QUERY_LIMITED
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        kernel32.CloseHandle(h)
        return buf.value if ok else ""
    except Exception:
        return ""


def injection_allowed(hwnd):
    """能不能对这个窗口发模拟滚轮。

    浏览器、WeGame、Electron 这类窗口不响应滚轮消息（实测 WM_MOUSEWHEEL 发
    过去毫无反应），只能靠真实输入。真实输入在游戏里有被反作弊判成外挂的
    风险，所以这里先划死线：进程像游戏 / 窗口是整屏全屏，一律不注入。
    """
    if not hwnd:
        return False
    low = _proc_path(hwnd).lower()
    if any(k in low for k in GAME_HINTS):
        log("long no-inject: game process %s" % _safe_path(low))
        return False
    r = _win_rect(hwnd)
    if not r:
        return False
    sw = user32.GetSystemMetrics(0)
    sh = user32.GetSystemMetrics(1)
    if (r[2] - r[0]) >= sw - 2 and (r[3] - r[1]) >= sh - 2:
        log("long no-inject: fullscreen window %s" % (r,))
        return False
    return True


def find_scroll_target(rect, hwnd=None):
    """决定用哪条通道滚动这个窗口，返回 (目标, 屏幕矩形, 通道)。

    通道一 "vscroll"：窗口里有带 WS_VSCROLL 的控件，发 WM_VSCROLL 就等于
        拖它自己的滚动条——不碰鼠标键盘，记事本/资源管理器/列表类都走这条。
    通道二 "wheel"：Chromium/CEF 这类自绘窗口，没有系统滚动接口，只有真实
        滚轮能让它动（ShareX 的默认做法也是这个）。有反作弊风险的窗口不发。
    都不行返回 (None, None, None)，由上层提示「不支持」。
    """
    x, y, w, h = rect
    root = hwnd
    try:
        cur = user32.WindowFromPoint(POINT(x + w // 2, y + h // 2))
    except Exception:
        cur = None
    if not root and cur:
        root = user32.GetAncestor(cur, 2)
    for _ in (() if _self_drawn(root or cur) else range(8)):
        if not cur:
            break
        try:
            style = user32.GetWindowLongW(cur, GWL_STYLE)
        except Exception:
            style = 0
        if style & WS_VSCROLL:
            r = _win_rect(cur)
            if r and (r[2] - r[0]) >= 80 and (r[3] - r[1]) >= 80:
                return cur, (r[0], r[1], r[2] - r[0], r[3] - r[1]), "vscroll"
        try:
            parent = user32.GetParent(cur)
        except Exception:
            parent = None
        if not parent or parent == cur:
            break
        cur = parent
    # 没有系统滚动接口：退到真实滚轮，但要先过反作弊那道闸
    if root and injection_allowed(root):
        r = _win_rect(root)
        if r and (r[2] - r[0]) >= 160 and (r[3] - r[1]) >= 160:
            return root, (r[0], r[1], r[2] - r[0], r[3] - r[1]), "wheel"
    return None, None, None


class LongShot(object):
    """长截图引擎 v2。

    与 v1 的根本区别：**位移不再靠猜，贴图前必须校验**。

      * 有滚动条（Win32）：读 GetScrollInfo 拿真实位置，必要时绝对定位；
      * 没滚动条（浏览器 / Electron）：滚轮 + 「已标定值 ±40%」窗口内测量；
      * 两条路都必须通过**重叠区校验**（≥90% 行吻合）才允许贴图。
        校验不过就从基准帧重新量（继续滚、累计位移），再不行就停下并说明
        原因——宁可少拼一段，也绝不产出错图。

    已知位移之后，「哪些行没跟着滚」就是精确解：固定栏（工具栏/状态栏/
    吸顶条）不再靠灰度或哈希去猜，两帧按已知偏移一对齐就分出来了。

    adapter 需要提供：
        grab() -> RGB Image / None
        scroll(d, n)
        status(text) / poll() / sleep(sec)
        pos() -> int | None     滚动条位置（单位数），没有滚动条返回 None
        seek(units) -> bool     绝对定位（可选，没有就退化成逐格滚）
    """

    def __init__(self, ad, w, h, exact=False, direction=0, auto_save=False):
        self.ad = ad
        self.w, self.h = w, h
        # exact 现在只影响「提示文案」：固定栏一律按实测剔除，不再区分
        # 用户手框还是预填框——边界靠用户，固定栏靠已知位移，都不需要猜。
        self.exact = exact
        self.start_dir = direction
        self.auto_save = auto_save

        self.anchor_img = None
        self.anchor_st = 0
        self.anchor_sb = 0
        self.parts = []            # 新内容条带（按抓取顺序）
        self.footer_img = None     # 底部固定栏，拼完补一次
        self.dir = 0
        self.reason = ""
        self.limit = False
        self.gaps = 0
        self.total = 0
        self.st = 0
        self.sb = 0
        self.x0, self.x1 = 0, w
        self.mx0, self.mx1 = 0, w     # 测量用的列范围（默认整宽；见 _exclude_chrome）
        self._mask_any = [False] * w     # 任何一步里变过的列
        self._mask_all = [True] * w      # 每一步都变过的列
        self._shifts = []
        self._steps = 0
        self._panel_votes = [0] * w      # 每一列被判定为「静态面板」的步数
        self._end_after_commit = False
        self._last_commit = None
        self._base_img = None
        self._last_x0, self._last_x1 = 0, w
        self.px_per_notch = 0.0    # 0 = 还没标定
        self.unit_px = 0.0         # 滚动条 1 单位 = 多少像素（0 = 未标定）
        self.keep_limit = 240.0
        self.step_gap = 0.35
        self.max_notches = 8       # 累计这么多还量不出来就认输
        self.max_rows = min(12000, max(1500, 24000000 // max(1, w)))
        self._t0 = 0.0
        self._last_text = ""
        self._last_status = 0.0
        self._flip_tried = False
        self._status_has_prog = None   # adapter.status 收不收进度（None=未探测）

    # ------------------------------------------------------------ 提示条
    def _say(self, key, force=False, **kw):
        text = T(key, **kw)
        now = time.time()
        if (not force and text == self._last_text
                and now - self._last_status < 0.4):
            return
        self._last_text, self._last_status = text, now
        try:
            prog = None
            fn = getattr(self.ad, "progress", None)
            if fn is not None:
                try:
                    prog = fn()
                except Exception:
                    prog = None
            if self._status_has_prog is None:
                self._status_has_prog = fn is not None
            if self._status_has_prog:
                self.ad.status(text, prog)
            else:
                self.ad.status(text)
        except Exception:
            pass

    # ------------------------------------------------------------ 抓帧
    def _grab(self):
        try:
            img = self.ad.grab()
        except Exception:
            log("long grab error:\n" + traceback.format_exc())
            return None
        if img is None or img.size != (self.w, self.h):
            return None
        return img

    def _settle(self, tries=6):
        """抓到「连续两帧完全一致」为止：滚动动画的中间帧是混合画面，
        拿它去比对会把位移算错，而且校验也发现不了（拖影照样能匹配）。"""
        prev = None
        for _ in range(tries):
            cur = self._grab()
            if cur is None:
                self.ad.sleep(0.05)
                continue
            if prev is not None and \
                    ImageChops.difference(prev, cur).getbbox() is None:
                return cur
            prev = cur
            self.ad.sleep(0.05)
        return prev

    def _sig(self, img, x0, x1):
        """逐行签名，但只在「测量列范围」里取。

        贴边的滚动条滑块会跟着内容一起滚，整宽签名会被它污染：实测 884 宽的
        记事本里，只有 868..882 这 15 列在按真值对齐后仍然不同，却足以把吻合率
        从 1.0 拉到 0.873（< 0.9 门槛），于是所有候选都被判为不可信。
        """
        x0 = max(int(x0), self.mx0)
        x1 = min(int(x1), self.mx1)
        if x1 - x0 < 16:            # 区间被夹得太窄：退回整个测量范围
            x0, x1 = self.mx0, self.mx1
        return _row_sigs(img, x0, x1)

    def _exclude_chrome(self, base_img, cur, s, d):
        """把「贴着左右边缘、按位移 s 对齐后仍在变的窄条带」剔出测量范围。

        这类条带是滚动条滑块之类的 chrome：它每一步都变，但和内容位移无关。

        **只在所有差异列都落在这种条带里时才剔**：只要内部还有差异，说明
        是内容真的没对上（动画残影、滚动没生效……），那就不能用「少看几列」
        来掩盖问题。返回是否真的收窄了范围。
        """
        if not base_img or not cur or s < 2:
            return False
        h = min(self.h - s, 480)
        if h < 24:
            return False
        if d > 0:
            a = cur.crop((0, 0, self.w, h))
            b = base_img.crop((0, s, self.w, s + h))
        else:
            a = cur.crop((0, s, self.w, s + h))
            b = base_img.crop((0, 0, self.w, h))
        diff = ImageChops.difference(a, b).convert("L")
        # 先阈值化，再把每一列压成 1 个像素（BOX 平均 = 该列差异行的占比），
        # 这样「哪些列有差异」是 C 速度算出来的，不必逐像素在 Python 里扫。
        bin_ = diff.point([0] * 9 + [255] * 247)
        col = bin_.resize((self.w, 1), _BOX)
        bad = [x for x in range(self.w) if col.getpixel((x, 0)) > 0]
        if not bad:
            return False
        runs = []
        for x in bad:
            if runs and x == runs[-1][1] + 1:
                runs[-1][1] = x
            else:
                runs.append([x, x])
        nx0, nx1 = self.mx0, self.mx1
        for (x0, x1) in runs:
            if x1 - x0 + 1 > 40:
                return False            # 太宽：不是滚动条，别乱剔
            if x0 <= 6:
                nx0 = max(nx0, x1 + 3)
            elif x1 >= self.w - 7:
                nx1 = min(nx1, x0 - 2)
            else:
                return False            # 内部差异：内容真的没对上
        if (nx0, nx1) == (self.mx0, self.mx1):
            return False
        if nx1 - nx0 < 64:
            return False                # 剔完就没剩多少可量的了
        log("long chrome strip excluded: measure x %d..%d -> %d..%d"
            % (self.mx0, self.mx1, nx0, nx1))
        self.mx0, self.mx1 = nx0, nx1
        return True

    def _pos(self):
        try:
            return self.ad.pos()
        except AttributeError:
            return None
        except Exception:
            return None

    # ------------------------------------------------------------ 活动列
    def _active_mask(self, a_img, b_img):
        """两帧之间「这一列真的变了」的布尔表；两帧完全一样时返回 None。"""
        try:
            if ImageChops.difference(a_img, b_img).getbbox() is None:
                return None
            g = ImageChops.difference(a_img, b_img).convert("L")
            g = g.point(lambda v: 255 if v > 8 else 0)
            col = g.resize((self.w, 1), Image.BOX)
            px = col.load()
            # 阈值 10 ≈ 4% 的行发生变化：稀疏标记（图标、圆点）也能被认出来，
            # 而静态面板里的小动画（时钟、进度条）仍然够不着。
            return [px[x, 0] > 10 for x in range(self.w)]
        except Exception:
            return [True] * self.w

    @staticmethod
    def _close_gaps(mask, gap=40):
        """把 gap 以内的空隙补上：内容里的稀疏标记（图标、圆点）不算「没变化」。"""
        out = list(mask)
        n = len(out)
        i = 0
        while i < n:
            if out[i]:
                i += 1
                continue
            j = i
            while j < n and not out[j]:
                j += 1
            if i > 0 and j < n and (j - i) <= gap:
                for k in range(i, j):
                    out[k] = True
            i = j
        return out

    @staticmethod
    def _longest_run(mask):
        best, best_len, run = 0, 0, -1
        for x, v in enumerate(mask):
            if v:
                if run < 0:
                    run = x
            elif run >= 0:
                if x - run > best_len:
                    best_len, best = x - run, run
                run = -1
        if run >= 0 and len(mask) - run > best_len:
            best_len, best = len(mask) - run, run
        return best, best_len

    def _active_ranges(self, mask, k=3):
        """由活动列推出本次**测量**用的横向范围（最多 k 个，按长度降序）。

        画面里可能同时有好几段在变：真正在滚的那一栏 + 每帧都变的浮层
        （时间戳、输入中提示）。只取最长的一段可能正好选中浮层，
        所以把候选都留着，让调用方挑第一个能量出位移的。
        """
        if mask is None or not any(mask):
            return []
        closed = self._close_gaps(mask)
        runs = []
        run = -1
        for x, v in enumerate(closed):
            if v:
                if run < 0:
                    run = x
            elif run >= 0:
                runs.append((run, x))
                run = -1
        if run >= 0:
            runs.append((run, len(closed)))
        runs = [r for r in runs if r[1] - r[0] >= 24]
        if not runs:
            return [(0, self.w)]
        runs.sort(key=lambda t: t[0] - t[1])
        return [(max(0, a - 2), min(self.w, b + 2)) for a, b in runs[:k]]

    def _active_x(self, mask):
        """由活动列推出本次**测量**用的横向范围。

        测量必须在真正在滚的那一栏里做：把静态侧栏算进去，重叠区校验率
        会被拉到 0。输出范围不在这里决定——见 build()，那里用多步累积的
        证据判断，避免「这一步恰好周期对齐」时把正文裁掉。
        """
        if mask is None:
            return None
        closed = self._close_gaps(mask)
        best, best_len = self._longest_run(closed)
        if best_len < 24:
            return 0, self.w
        return max(0, best - 2), min(self.w, best + best_len + 2)

    # ------------------------------------------------------------ 已知位移下的分类与校验
    @staticmethod
    def _content(up, down, y, s):
        """up 的第 y 行是否等于 down 的第 y+s 行（内容跟着滚了 s）。"""
        return y + s < len(up) and up[y] == down[y + s]

    def _split_fixed(self, up, down, s):
        """按已知位移把两帧切成：顶部固定栏 st / 底部固定栏 sb。

        判据是「这一行既没跟着滚（up[y]==down[y]），又不是内容
        （up[y]!=down[y+s]）」。内容本身重复时两个条件可能同时成立，
        此时按内容处理——宁可少剔一行，也不要把正文当固定栏切掉。
        """
        n = len(up)
        st = 0
        while st < n - s and up[st] == down[st] \
                and not self._content(up, down, st, s):
            st += 1
        sb = 0
        while sb < n - s - st and up[n - 1 - sb] == down[n - 1 - sb] \
                and not self._content(up, down, n - 1 - sb, s):
            sb += 1
        # 太短的「不动」几乎一定是误判（正文里碰巧对齐的几行），按固定栏
        # 处理会白白吃掉内容；真实的工具栏/状态栏都在十几行以上。
        if st < 12:
            st = 0
        if sb < 12:
            sb = 0
        return st, sb

    def _verify(self, up, down, s, st, sb):
        """重叠区里有多少比例的行真的对上了。"""
        n = len(up)
        lo, hi = st, n - sb - s
        if hi - lo < 12:
            return 0.0
        ok = 0
        for y in range(lo, hi):
            if up[y] == down[y + s]:
                ok += 1
        return ok / float(hi - lo)

    # ------------------------------------------------------------ 测量
    def _vote(self, up, down, lo, hi):
        """逐行签名投票：up[y] == down[v] 记 s = v - y。"""
        pos_d = {}
        for y, sg in enumerate(down):
            pos_d.setdefault(sg, []).append(y)
        votes = {}
        for y in range(0, len(up), 2):
            cands = pos_d.get(up[y])
            if not cands or len(cands) > 60:
                continue
            for v in cands:
                s = v - y
                if lo <= s <= hi:
                    votes[s] = votes.get(s, 0) + 1
        if not votes:
            return []
        return sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))[:12]

    def _measure_cands(self, up, down, expect, wide=False):
        """在 expect 附近量位移，返回**所有通过校验**的候选（升序）。

        周期内容下会有好几个候选都能 100% 校验通过（真实位移、真实位移 ±k 个
        周期），所以这里不能只留一个——选哪个要靠调用方结合「页面是不是
        到底了」来定。
        """
        n = len(up)
        if wide:
            lo, hi = 2, max(3, n - 24)
        elif self.px_per_notch > 0 and expect > 0:
            lo = max(2, int(expect * 0.6) - 2)
            hi = min(n - 24, int(expect * 1.4) + 4)
            if hi <= lo:
                lo, hi = 2, max(3, n - 24)
        else:
            lo, hi = 2, max(3, n - 24)
        out = []
        for s, _votes in self._vote(up, down, lo, hi):
            for cand in (s - 1, s, s + 1):
                if cand < 2 or cand > n - 24 or cand in out:
                    continue
                if self._sharp(up, down, cand):
                    out.append(cand)
        return sorted(out)

    def _sharp(self, up, down, cand):
        """候选必须「锐利」：它的吻合率要明显高于 ±3px 处的吻合率。

        内容偏均匀（大片空白、纯色块）时，邻近位移都能达到 0.9 以上，
        这时任何候选都不可信——宁可判为量不出来，也不能拿它去贴图。
        """
        n = len(up)
        st, sb = self._split_fixed(up, down, cand)
        base = self._verify(up, down, cand, st, sb)
        if base < 0.9:
            return False
        for other in (cand - 3, cand + 3):
            if other < 2 or other > n - 24:
                continue
            st2, sb2 = self._split_fixed(up, down, other)
            if self._verify(up, down, other, st2, sb2) > base - 0.05:
                return False
        return True

    def _probe_end(self, ref_img, d):
        """探一格看页面还能不能动。返回 (是否到底, 滚了几格)。

        这是判断「最后一步是不是被夹住」的唯一办法：被夹住时真实位移远小于
        预期，而像素上它和「完整一步 + 周期混叠」完全一样，量不出来。
        """
        self.ad.scroll(d, 1)
        self.ad.sleep(self.step_gap)
        nxt = self._settle(tries=2)
        if nxt is None:
            return True, 1
        return self._active_mask(ref_img, nxt) is None, 1

    # ------------------------------------------------------------ 提交
    def _commit(self, cur, s, st, sb, d):
        h = self.h
        if d > 0:
            strip = cur.crop((0, h - sb - s, self.w, h - sb))
        else:
            strip = cur.crop((0, st, self.w, st + s))
        first = not self.parts
        self._last_commit = dict(cur=cur, base=self._base_img, s=s, d=d,
                                 x0=self._last_x0, x1=self._last_x1)
        self.parts.append(strip)
        if first:
            # 首帧能进长图的只有中间正文，固定栏不算进总高度
            self.anchor_st, self.anchor_sb = st, sb
            self.total = max(1, (h - st - sb)) + s
        else:
            self.total += s
        self.st, self.sb = st, sb
        if sb >= 6:
            self.footer_img = cur.crop((0, h - sb, self.w, h))

    # ------------------------------------------------------------ 主循环
    def _step_px(self):
        ch = max(60, self.h - self.st - self.sb)
        return max(40, int(ch * 0.5))

    def auto(self, d):
        self.dir = d
        base_img = self.anchor_img
        base_pos = self._pos()
        notches = 0
        # 适配器能给权威 unit_px 时优先用它（UIA 自己算得出），不要靠下面的
        # 像素标定：高度重复内容上 shift 是周期混叠的错值（实测 px/notch 量成
        # 4.0 而非 100），会把完全正确的 pos 换算成错的 unit_px，真值分支整条失效。
        if self.unit_px <= 0:
            try:
                ex = self.ad.exact_unit_px()
            except Exception:
                ex = None
            if ex and ex > 0:
                self.unit_px = float(ex)
                log("long unit_px from adapter=%.6f" % self.unit_px)
        if d > 0:
            self._say("long_auto", h=self.total, n=1, force=True)
        else:
            self._say("long_auto_up", h=self.total, n=1, force=True)

        while True:
            if time.time() - self._t0 > 600:
                self.reason = "timeout"
                break
            ev = self.ad.poll()
            if ev == "esc":
                self.reason = "esc"
                break
            if ev == "enter":
                self.reason = "stopped"
                break
            if self.total >= self.max_rows:
                self.limit = True
                break

            # ---- 发滚动：能绝对定位就定位，否则逐格滚
            # 注意：seek() 必须由 adapter 显式声明可用（use_seek）——真机上它会
            # 「报告成功但画面没动」，默认关闭；真值只用来量位移，不用来驱动滚动。
            step = self._step_px()
            pos_before = self._pos()
            if (pos_before is not None and base_pos is not None
                    and self.unit_px > 0
                    and getattr(self.ad, "use_seek", False)):
                units = max(1, int(round(step / self.unit_px)))
                target = pos_before + (units if d > 0 else -units)
                try:
                    self.ad.seek(target)
                except Exception:
                    self.ad.scroll(d, units)
                notches += units
            else:
                n = max(1, min(3, int(round(
                    step / max(1.0, self.px_per_notch or 100.0)))))
                self.ad.scroll(d, n)
                notches += n
            self.ad.sleep(self.step_gap)

            cur = self._settle()
            if cur is None:
                self.reason = "noframe"
                break

            pos = self._pos()
            # 贴边滚动条滑块会跟着内容一起滚，它有两个坏处：
            #   1. 污染整宽行签名——实测 884 宽里只有 868..882 这 15 列在对齐后
            #      仍不同，却把吻合率从 1.0 拉到 0.873（< 0.9 门槛），所有候选
            #      都被判不可信；
            #   2. 让「内容其实没动、只有滑块动了」被误判成「内容变了」。
            # 所以先按估计位移把它剔出测量范围，再判活动列。
            s_est = 0
            if pos is not None and base_pos is not None and self.unit_px > 0:
                s_est = int(round(abs(pos - base_pos) * self.unit_px))
            elif self.px_per_notch > 0:
                s_est = int(round(notches * self.px_per_notch))
            if 2 <= s_est <= self.h - 24:
                self._exclude_chrome(base_img, cur, s_est, d)
            if self.mx0 == 0 and self.mx1 == self.w:
                # 还没标定、也没有滚动条真值时 s_est 是 0：先拿整宽签名投票
                # 得到候选位移再判。否则第一步就被滑块污染，永远标定不出来
                # （真机实测：没有滚动条真值的通道会一直 unverified）。
                b0 = self._sig(base_img, 0, self.w)
                c0 = self._sig(cur, 0, self.w)
                up0, down0 = (c0, b0) if d > 0 else (b0, c0)
                for s_try, _v in self._vote(up0, down0, 2,
                                            max(3, len(up0) - 24))[:3]:
                    if self._exclude_chrome(base_img, cur, s_try, d):
                        break

            mask = self._active_mask(base_img, cur)
            if mask is not None and (self.mx0 > 0 or self.mx1 < self.w):
                # 测量范围之外的列（滚动条等 chrome）不参与「有没有变化」的判断
                for x in range(self.w):
                    if x < self.mx0 or x >= self.mx1:
                        mask[x] = False
            ranges = self._active_ranges(mask)
            if not ranges:
                # 两帧一模一样：要么没滚动，要么正好滚了一个内容周期
                if pos is not None and pos_before is not None \
                        and pos == pos_before:
                    self.reason = "end"
                    break
                if notches >= self.max_notches:
                    self.reason = "periodic" if not self.parts else "end"
                    break
                continue
            # 固定栏（工具栏/状态栏）用**整宽**行签名判定：只看测量范围的话，
            # 范围里恰好周期对齐的几行正文会被误当成固定栏，白白吃掉顶部内容。
            bfull = self._sig(base_img, 0, self.w)
            cfull = self._sig(cur, 0, self.w)
            fup, fdown = (cfull, bfull) if d > 0 else (bfull, cfull)

            probe_moved = 0
            at_end = False
            if self.px_per_notch > 0:
                at_end, probe_moved = self._probe_end(cur, d)
            expect = notches * (self.px_per_notch or 100.0)

            best = None            # (score, shift, x0, x1)
            ambiguous_end = False
            for (rx0, rx1) in ranges:
                bs = self._sig(base_img, rx0, rx1)
                cs = self._sig(cur, rx0, rx1)
                up, down = (cs, bs) if d > 0 else (bs, cs)
                rich = len(set(bs))          # 区间内容越丰富，量出来的越可信
                # 有滚动条真值：先按预测位移校验。
                #
                # 位移真值不受「发出去的滚动有几条没生效」影响——那正是像素测量
                # 在高度重复内容上频带拒绝、提前 unverified 的原因（真机实测：
                # 记事本 600 行 "LINE %04d"，关掉时 29 段 / 3517px 就停）。
                # adapter 要显式声明 use_pos_truth 才会走这条分支。
                if (getattr(self.ad, "use_pos_truth", False)
                        and pos is not None and base_pos is not None
                        and self.unit_px > 0):
                    guess = int(round(abs(pos - base_pos) * self.unit_px))
                    if 2 <= guess <= self.h - 24:
                        st, sb = self._split_fixed(fup, fdown, guess)
                        if self._verify(up, down, guess, st, sb) >= 0.9:
                            best = (0, -rich, guess, rx0, rx1)
                            break
                cands = self._measure_cands(up, down, expect)
                if not cands:
                    cands = self._measure_cands(up, down, 0.0, wide=True)
                if not cands:
                    continue
                if self.px_per_notch <= 0:
                    # 还没标定：预期不可信，混叠候选总是更大，取最小
                    cand = (cands[0], cands[0])
                elif at_end:
                    if len(cands) > 1:
                        # 最后一步有歧义（被夹住 vs 完整一步的混叠），像素上
                        # 区分不了：这个区间不可用，看别的区间有没有确定答案
                        ambiguous_end = True
                        continue
                    cand = (cands[0], 0)
                else:
                    band_lo, band_hi = expect * 0.75, expect * 1.25
                    in_band = [c for c in cands
                               if band_lo <= c <= band_hi]
                    if not in_band:
                        continue
                    c0 = min(in_band, key=lambda c: abs(c - expect))
                    cand = (c0, abs(c0 - expect))
                score = (cand[1], -rich)
                if best is None or score < best[:2]:
                    best = (cand[1], -rich, cand[0], rx0, rx1)
            if best is None:
                if ambiguous_end:
                    # 页面到底、且没有哪个区间能给出确定答案：宁可少拼这一段
                    self.gaps += 1
                    self.reason = "end"
                    log("long last step ambiguous expect=%.1f" % expect)
                    break
                shift = 0
            else:
                shift, x0, x1 = best[2], best[3], best[4]
            if not shift:
                if notches >= self.max_notches or \
                        notches * (self.px_per_notch or 100.0) > self.h * 0.85:
                    self.gaps += 1
                    self.reason = "unverified"
                    log("long unverified notches=%d px/notch=%.1f"
                        % (notches, self.px_per_notch))
                    break
                continue

            st, sb = self._split_fixed(fup, fdown, shift)
            self._base_img = base_img
            self._last_x0, self._last_x1 = x0, x1
            # 累积「哪些列变过」的证据，build() 用它决定要不要裁掉静态侧栏
            self._steps += 1
            self._shifts.append(shift)
            for x in range(self.w):
                if mask[x]:
                    self._mask_any[x] = True
                else:
                    self._mask_all[x] = False
            pm = self._panel_mask(*( (cur, base_img) if d > 0
                                   else (base_img, cur) ), shift)
            if pm:
                for x in range(self.w):
                    if pm[x]:
                        self._panel_votes[x] += 1
            if self.px_per_notch <= 0 and notches > 0:
                self.px_per_notch = float(shift) / notches
                log("long calibrated px/notch=%.1f" % self.px_per_notch)
            if (pos is not None and base_pos is not None
                    and self.unit_px <= 0 and pos != base_pos):
                self.unit_px = float(shift) / abs(pos - base_pos)
                log("long calibrated unit_px=%.2f" % self.unit_px)
            self._commit(cur, shift, st, sb, d)
            log("long +%d px total=%d st=%d sb=%d" % (shift, self.total,
                                                      st, sb))
            base_img = cur
            base_pos = pos
            # 探测时已经多滚了几格，下一次预期要把它们算进去
            notches = probe_moved
            if self._end_after_commit:
                self.reason = "end"
                break
            key = "long_auto" if d > 0 else "long_auto_up"
            self._say(key, h=self.total, n=len(self.parts) + 1)

        if self.reason in ("end", "unverified", "periodic"):
            self._say("long_end" if d > 0 else "long_end_up",
                      h=self.total, force=True)
        elif self.reason == "stopped":
            self._say("long_stopped", h=self.total, force=True)

    # ------------------------------------------------------------ 出图
    def _panel_mask(self, up_img, down_img, s):
        """哪些列是「静态面板」：既不跟着内容滚（up[y] != down[y+s]），
        自己也不变（up[y] == down[y]）。这是已知位移下的精确判据，
        比「哪些列变了」可靠——周期对齐时正文也会看起来不变。"""
        w, h = self.w, self.h
        if s <= 0 or s >= h - 8:
            return None
        try:
            a = up_img.crop((0, 0, w, h - s))
            b = down_img.crop((0, s, w, h))
            dc = ImageChops.difference(a, b).convert("L")
            dc = dc.point(lambda v: 255 if v > 8 else 0)
            ds = ImageChops.difference(up_img, down_img).convert("L")
            ds = ds.point(lambda v: 255 if v > 8 else 0)
            cc = dc.resize((w, 1), Image.BOX).load()
            cs = ds.resize((w, 1), Image.BOX).load()
            # 面板 = 自己几乎不变（<10% 的行不同）+ 按位移对不上（>2% 的行不同）
            #        + 对不上的比例明显高于自身变化。
            # 大片纯色的面板在任何位移下都「对得上」，所以不能要求高比例；
            # 空白边距两边都是 0，不会被误判；真实正文则是「自己变、按位移对得上」。
            return [cs[x, 0] <= 26 and cc[x, 0] >= 6 and cc[x, 0] > cs[x, 0] * 2
                    for x in range(w)]
        except Exception:
            return None

    def _final_x(self):
        """出图横向范围。

        判据用「已知位移」下的精确结论：某几列每一步都既不跟着内容滚、
        自己也不变，就是静态面板。面板不一定顶到窗口边缘，所以再沿着
        「从未变过的列」把它延伸到边缘，然后整段裁掉。
        中间出现面板、或证据不足，就保持用户框的整宽。
        """
        if self._steps < 2:
            return 0, self.w
        panel = [v >= self._steps for v in self._panel_votes]
        if sum(1 for v in panel if v) < max(16, int(self.w * 0.15)):
            return 0, self.w
        never = [not v for v in self._mask_any]

        def extend_left(x):
            while x > 0 and never[x - 1]:
                x -= 1
            return x

        def extend_right(x):
            while x < self.w and never[x]:
                x += 1
            return x

        # 找出所有面板区间，只认贴边的（左侧或右侧）
        runs = []
        x = 0
        while x < self.w:
            if panel[x]:
                y = x
                while y < self.w and panel[y]:
                    y += 1
                runs.append((x, y))
                x = y
            else:
                x += 1
        left = 0
        right = self.w
        for (a, b) in runs:
            if extend_left(a) == 0:
                left = max(left, b)
            if extend_right(b) == self.w:
                # 面板内侧常留一条纯色窄边（判据认不出它是面板），
                # 向内再收最多 24px，避免这条静态窄边在长图里逐段重复
                inner, k = a, 0
                while inner > 0 and never[inner - 1] and k < 24:
                    inner -= 1
                    k += 1
                right = min(right, inner)
        if left == 0 and right == self.w:
            return 0, self.w
        if (right - left) < int(self.w * 0.3):
            return 0, self.w
        return max(0, left - 2), min(self.w, right + 2)

    def build(self):
        if self.anchor_img is None:
            return None
        self.x0, self.x1 = self._final_x()
        a = self.anchor_img.crop((self.x0, self.anchor_st, self.x1,
                                  self.h - self.anchor_sb))
        strips = list(self.parts)
        if self.dir < 0:
            strips.reverse()
        if self.x0 or self.x1 != self.w:
            strips = [p.crop((self.x0, 0, self.x1, p.height)) for p in strips]
        pieces = ([a] + strips) if self.dir >= 0 else (strips + [a])
        height = sum(p.height for p in pieces)
        foot = None
        if self.footer_img is not None:
            foot = self.footer_img
            if self.x0 or self.x1 != self.w:
                foot = foot.crop((self.x0, 0, self.x1, foot.height))
            height += foot.height
        out = Image.new("RGB", (self.x1 - self.x0, max(1, height)),
                        (255, 255, 255))
        y = 0
        for p in pieces:
            out.paste(p, (0, y))
            y += p.height
        if foot is not None:
            out.paste(foot, (0, y))
        return out

    # ------------------------------------------------------------ 入口
    def run(self):
        self._t0 = time.time()
        direction = self.start_dir
        if not direction:
            self._say("long_pick", force=True)
            while True:
                if time.time() - self._t0 > 60:
                    self.reason = "timeout"
                    return None
                ev = self.ad.poll()
                if ev == "esc":
                    self.reason = "esc"
                    return None
                if ev in ("down", "up"):
                    direction = 1 if ev == "down" else -1
                    break
                self.ad.sleep(0.02)

        first = self._settle()
        if first is None:
            self.reason = "noframe"
            return None
        self.anchor_img = first
        self.total = max(1, self.h - self.anchor_st - self.anchor_sb)
        self._t0 = time.time()

        self.auto(direction)
        if self.reason == "esc":
            return None
        if not self.parts and self.reason in ("end", "periodic") \
                and not self._flip_tried:
            other = -direction
            self._flip_tried = True
            self.reason = ""
            self._say("long_flip_down" if other > 0 else "long_flip_up",
                      force=True)
            self.ad.sleep(0.7)
            self.auto(other)
            if self.reason == "esc":
                return None
        if not self.parts:
            if self.reason == "periodic":
                self._say("long_periodic", force=True)
            elif self.reason == "end":
                self._say("long_edge_up" if direction < 0
                          else "long_edge_down", force=True)
            return self.build()

        if not self.auto_save and self.reason in ("end", "unverified",
                                                  "periodic", "limit"):
            # 非自动保存路径：停下来让用户看一眼，Enter 收工 / Esc 放弃
            t0 = time.time()
            while time.time() - t0 < self.keep_limit:
                ev = self.ad.poll()
                if ev == "esc":
                    self.reason = "esc"
                    return None
                if ev == "enter":
                    break
                self.ad.sleep(0.05)
        return self.build()


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, s):
        s = s.strip("{}")
        p = s.split("-")
        return cls(int(p[0], 16), int(p[1], 16), int(p[2], 16),
                   (ctypes.c_ubyte * 8)(
                       *[int(p[3][i:i + 2], 16) for i in (0, 2)]
                       + [int(p[4][i:i + 2], 16)
                          for i in (0, 2, 4, 6, 8, 10)]))


# 这些 GUID 是从本机注册表实测读出来的（HKCR\CLSID、HKCR\Interface 的默认值），
# 不是凭记忆写的 —— 记忆里的 IID 是错的。
_CLSID_CUAUTOMATION = _Guid.parse("{FF48DBA4-60EF-4201-AA87-54103EEF594E}")
_IID_IUAUTOMATION = _Guid.parse("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}")
_UIA_SCROLL_PATTERN_ID = 10004

# vtable 槽位：全部由 .tools/ 下的探针实测 + 语义验证（不是照文档抄）。
#   验证方式：QI 到 IUIAutomationTreeWalker / 用返回节点的原生窗口父子关系判定
#   坑：TreeWalker 的 3~8 槽位全都返回元素，只看「hr=0 且有指针」会把
#       GetParentElement 误判成 GetFirstChildElement；也不要试 9 以上（带
#       CacheRequest 参数的变体，参数个数不对会破坏栈，实测直接 access violation）。
_UIA_EFH = 6            # IUIAutomation::ElementFromHandle
_UIA_CVW = 14           # IUIAutomation::get_ControlViewWalker
_UIA_W_FIRST = 4        # TreeWalker::GetFirstChildElement
_UIA_W_NEXT = 6         # TreeWalker::GetNextSiblingElement
_UIA_E_GCP = 16         # Element::GetCurrentPattern
_UIA_E_CT = 21          # Element::CurrentControlType
_UIA_S_PCT = 6          # ScrollPattern::CurrentVerticalScrollPercent
_UIA_S_VIEW = 8         # ScrollPattern::CurrentVerticalViewSize
_UIA_S_SCROLLABLE = 10  # ScrollPattern::CurrentVerticallyScrollable (BOOL)
_UIA_CT_DOCUMENT = 50030


def _uia_vtbl(p):
    return ctypes.cast(
        p, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents


def _uia_call(p, slot, restype, argtypes, *a):
    f = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(
        _uia_vtbl(p)[slot])
    return f(p, *a)


def _uia_release(p):
    if p:
        try:
            _uia_call(p, 2, ctypes.c_ulong, [])
        except Exception:
            pass


class UiaScroll(object):
    """用 UIA ScrollPattern 读「自绘窗口」的滚动位置。

    为什么需要它：Chromium / Electron / CEF 这类自绘窗口没有系统滚动接口，
    wheel 通道只能靠像素测量位移 —— 高度重复的内容（表格、列表、代码块）
    上会因周期混叠而量不准，引擎只能诚实停下。UIA 能给出**严格线性**的位置
    真值（实测误差 0.00 px），正好补上这块。

    安全边界（与 seek() 的教训一致）：
      * 只当**位移候选**，仍要过 ≥90% 重叠区校验 —— 今天刚实测过 seek() 会
        「报告成功但画面一像素没动」，新真值同样不能免检；
      * 拿不到节点就返回 None，调用方退回原路径，绝不假装有真值。
    """

    def __init__(self, hwnd, view_h):
        self.hwnd = hwnd
        self.view_h = float(view_h)
        self.auto = None
        self.el = None
        self.ok = False
        self._unit_px = None

    # ------------------------------------------------------------ 建立连接
    def open(self):
        """连上 UIA 并找到主文档的可滚动节点。成功返回 True。"""
        try:
            # 必须自己初始化：OleInitialize 只在长截图入口调过，模块被单独导入
            # （测试 / 子进程）时没有它，CoCreateInstance 会返回
            # CO_E_NOTINITIALIZED(0x800401F0)。重复初始化是安全的（引用计数）。
            ole32.OleInitialize.restype = ctypes.c_long
            ole32.OleInitialize.argtypes = [ctypes.c_void_p]
            ole32.OleInitialize(None)
            ole32.CoCreateInstance.restype = ctypes.c_long
            ole32.CoCreateInstance.argtypes = [
                ctypes.POINTER(_Guid), ctypes.c_void_p, wintypes.DWORD,
                ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)]
            p = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(
                ctypes.byref(_CLSID_CUAUTOMATION), None, 1,
                ctypes.byref(_IID_IUAUTOMATION), ctypes.byref(p))
            if hr != 0 or not p.value:
                log("uia CoCreateInstance failed hr=0x%08X" % (hr & 0xFFFFFFFF))
                return False
            self.auto = p.value
        except Exception:
            log("uia init error:\n" + traceback.format_exc())
            return False
        # Chromium 要**连上客户端之后**才暴露完整 DOM 树：第一遍往往只扫到外壳
        # （实测 WorkBuddy 上第 1 遍 10 个节点、第 2 遍 469 个），所以扫两遍。
        for attempt in (1, 2):
            try:
                self.el = self._find_doc()
            except Exception:
                self.el = None
            if self.el:
                self.ok = True
                return True
            if attempt == 1:
                time.sleep(0.4)
        return False

    def _find_doc(self, max_nodes=6000, max_depth=40):
        """扫树挑主文档：ControlType 是 Document 且 ViewSize 最小。

        页内常有一堆小滚动容器（热搜榜、轮播），它们的 ViewSize 也在 100 以下，
        必须靠 ControlType 区分，否则会拿错节点。
        """
        root = ctypes.c_void_p()
        hr = _uia_call(self.auto, _UIA_EFH, ctypes.c_long,
                       [wintypes.HWND, ctypes.POINTER(ctypes.c_void_p)],
                       self.hwnd, ctypes.byref(root))
        if hr != 0 or not root.value:
            return None
        w = ctypes.c_void_p()
        hr = _uia_call(self.auto, _UIA_CVW, ctypes.c_long,
                       [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(w))
        if hr != 0 or not w.value:
            _uia_release(root.value)
            return None

        best = None
        best_key = None
        seen = 0
        # 遍历期间**不能**释放节点：还要拿它去取子节点（use-after-free 会直接崩，
        # 实测进程无任何输出就死掉）。全部留在 all_nodes 里，扫完统一释放。
        all_nodes = []
        queue = [(root.value, 0)]
        while queue and seen < max_nodes:
            el, depth = queue.pop(0)
            seen += 1
            all_nodes.append(el)
            sc = self._read(el)
            if sc and sc[0] and sc[2] < 99.5:
                try:
                    ct = ctypes.c_int(0)
                    _uia_call(el, _UIA_E_CT, ctypes.c_long,
                              [ctypes.POINTER(ctypes.c_int)],
                              ctypes.byref(ct))
                    ctv = int(ct.value)
                except Exception:
                    ctv = 0
                key = (0 if ctv == _UIA_CT_DOCUMENT else 1, sc[2])
                if best_key is None or key < best_key:
                    best, best_key = el, key
            if depth >= max_depth:
                continue
            child = self._step(w.value, _UIA_W_FIRST, el)
            while child:
                queue.append((child, depth + 1))
                child = self._step(w.value, _UIA_W_NEXT, child)
        _uia_release(w.value)
        for n in all_nodes:
            if n != best:
                _uia_release(n)
        return best

    def _step(self, w, slot, node):
        out = ctypes.c_void_p()
        try:
            hr = _uia_call(w, slot, ctypes.c_long,
                           [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                           node, ctypes.byref(out))
        except Exception:
            return None
        return out.value if hr == 0 and out.value else None

    def _read(self, el):
        """读 (可滚动?, 垂直百分比, 可视比例)；没有 ScrollPattern 返回 None。"""
        pat = ctypes.c_void_p()
        try:
            hr = _uia_call(el, _UIA_E_GCP, ctypes.c_long,
                           [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                           _UIA_SCROLL_PATTERN_ID, ctypes.byref(pat))
        except Exception:
            return None
        if hr != 0 or not pat.value:
            return None
        try:
            v = wintypes.BOOL(0)
            _uia_call(pat, _UIA_S_SCROLLABLE, ctypes.c_long,
                      [ctypes.POINTER(wintypes.BOOL)], ctypes.byref(v))
            pct = ctypes.c_double(0.0)
            hr2 = _uia_call(pat, _UIA_S_PCT, ctypes.c_long,
                            [ctypes.POINTER(ctypes.c_double)],
                            ctypes.byref(pct))
            view = ctypes.c_double(0.0)
            hr3 = _uia_call(pat, _UIA_S_VIEW, ctypes.c_long,
                            [ctypes.POINTER(ctypes.c_double)],
                            ctypes.byref(view))
            if hr2 != 0 and hr3 != 0:
                return None
            return (bool(v.value), pct.value, view.value)
        finally:
            _uia_release(pat.value)

    # ------------------------------------------------------------ 读数
    def read(self):
        if not self.ok or not self.el:
            return None
        try:
            return self._read(self.el)
        except Exception:
            return None

    def pos(self):
        """伪单位位置 = pct × 1000（引擎的 unit_px 会换算成像素）。"""
        sc = self.read()
        if not sc or not sc[0]:
            return None
        return int(round(sc[1] * 1000.0))

    def unit_px(self):
        """1 个伪单位 = 多少像素。**权威值，不靠像素测量反推**。

        引擎原来的标定是 `unit_px = shift / Δpos`，用的是像素量出来的 shift ——
        高度重复内容上 shift 是周期混叠的错值（实测 px/notch 量成 4.0 而非 100），
        于是把完全正确的 pos 换算成了错的 unit_px。这里用 UIA 自己的读数算：
        总高 = 视口高 / (ViewSize/100)，可滚动范围 = 总高 − 视口高。
        """
        if self._unit_px is not None:
            return self._unit_px
        sc = self.read()
        if not sc or sc[2] <= 0:
            return None
        total = self.view_h / (sc[2] / 100.0)
        rng = total - self.view_h
        if rng <= 0:
            return None
        self._unit_px = rng / 100000.0     # pos() 是 pct×1000
        return self._unit_px

    def progress(self):
        sc = self.read()
        if not sc or not sc[0]:
            return None
        return max(0.0, min(1.0, sc[1] / 100.0))

    def close(self):
        if self.el:
            _uia_release(self.el)
            self.el = None
        if self.auto:
            _uia_release(self.auto)
            self.auto = None
        self.ok = False


class _LongAdapter(object):
    """LongShot 的 Win32 适配层：抓帧、让控件自己滚、画提示条、读按键。

    滚动只发 WM_VSCROLL —— 这是 Windows 给滚动控件规定的标准接口，效果等于
    拖它自己的滚动条，和手机长截图「让系统滚动视图翻页」是同一个思路。全程
    不发模拟的鼠标/键盘输入，所以：
      * 反作弊看不到任何「外部输入」，不可能被当成外挂
      * 不抢焦点、不挪光标、不影响你正在干的事
    代价是只有自带滚动接口的窗口才能用。Chromium 系（浏览器 / WeGame /
    Electron）没有这个接口，会明确提示不支持，而不是硬滚。
    """

    def __init__(self, app, rect, target, frame, side, ox, oy,
                 kind="vscroll", anchor=None):
        self.app = app
        self.rect = rect
        self.kind = kind
        self.target = target
        # 滚轮是发给「光标下那个窗口」的，落点选错栏就会一格都不动。
        # 优先用用户按下空格时的位置（他正指着要截的那一栏），没有才退回框中心。
        if anchor and (rect[0] <= anchor[0] < rect[0] + rect[2]
                       and rect[1] <= anchor[1] < rect[1] + rect[3]):
            self.cx, self.cy = anchor
        else:
            self.cx = rect[0] + rect[2] // 2
            self.cy = rect[1] + rect[3] // 2
        self.frame = frame
        self.side = side
        self.ox, self.oy = ox, oy
        self._prev = {}
        self._edge_at = {}
        self._finish = False
        self.gate = None
        self.black = False
        self._first = True
        self.hook = KeyHook()
        self.hook.install()
        # wheel 通道（Chromium / Electron / CEF）没有系统滚动接口，位移只能靠
        # 像素测量 —— 高度重复内容上会因周期混叠量不准而提前停下。用 UIA 补上
        # 位置真值（实测严格线性、误差 0.00 px）。拿不到就退回原路径，不假装。
        self.uia = None
        if kind == "wheel" and target:
            try:
                u = UiaScroll(target, rect[3])
                if u.open():
                    self.uia = u
                    log("long uia attached pct=%s view=%s unit_px=%s"
                        % (u.read(), None, u.unit_px()))
                else:
                    u.close()
            except Exception:
                log("long uia attach failed:\n" + traceback.format_exc())
                self.uia = None

    # ------------------------------------------------------------ 滚动条真值
    def pos(self):
        """滚动条当前位置（单位数）。没有滚动条的窗口返回 None。

        wheel 通道走 UIA：返回 pct × 1000 的伪单位（引擎的 unit_px 会换算成像素）。
        """
        if self.uia:
            try:
                return self.uia.pos()
            except Exception:
                return None
        if self.kind != "vscroll" or not self.target:
            return None
        try:
            si = SCROLLINFO()
            si.cbSize = ctypes.sizeof(SCROLLINFO)
            si.fMask = SIF_RANGE | SIF_PAGE | SIF_POS
            if not user32.GetScrollInfo(self.target, SB_VERT,
                                        ctypes.byref(si)):
                return None
            if si.nMax <= si.nMin:
                return None
            return int(si.nPos)
        except Exception:
            return None

    def exact_unit_px(self):
        """1 个 pos() 单位 = 多少像素。**权威值，拿不到返回 None**。

        引擎原本靠 `unit_px = shift / Δpos` 标定，用的是像素量出来的 shift ——
        高度重复内容上 shift 是周期混叠的错值（实测 px/notch 量成 4.0 而非 100），
        于是把完全正确的 pos 换算成了错的 unit_px，真值分支整条失效。
        UIA 能自己算出来（总高 = 视口高 / (ViewSize/100)），所以优先用它。
        """
        if self.uia:
            try:
                return self.uia.unit_px()
            except Exception:
                return None
        return None

    def seek(self, units):
        """绝对定位到 units（等价于把滚动条拖到那一格）。

        **默认不被引擎使用**（见 use_seek）。真机探针（.tools/probe_seek.py）实测：
        记事本这类控件上 seek(+5)/seek(+15) 画面确实跟着动，但 seek(+30) 时
        GetScrollInfo 报的位置**等于目标**、画面却**一像素都没动**——也就是
        「报告成功但没滚」。引擎一旦按真值算出 630px 位移去校验，就必然失败，
        然后诚实地停下并丢掉后面的内容。所以步进仍用逐格滚（已验证），
        真值只用来**量位移**，不用来**驱动滚动**。
        """
        if self.kind != "vscroll" or not self.target:
            return False
        try:
            units = int(units)
            w = (units & 0xFFFF) << 16
            user32.SendMessageW(self.target, WM_VSCROLL,
                                SB_THUMBTRACK | w, 0)
            user32.SendMessageW(self.target, WM_VSCROLL,
                                SB_THUMBPOSITION | w, 0)
            return True
        except Exception:
            return False

    # 引擎是否可以用 seek() 步进。默认 False：见 seek() 的实测说明。
    use_seek = False

    # 引擎是否用「滚动条位置 × unit_px」直接算位移（位移真值）。
    # 真值不受「发出去的滚动有几条没生效」影响——那正是像素测量在高度重复
    # 内容上频带拒绝、提前 unverified 的原因。真机实测（记事本 600 行
    # "LINE %04d"）：关掉时 29 段 / 3517px 就 unverified，打开后能拼完整页。
    use_pos_truth = True

    # UIA 位置源（wheel 通道用）。类属性兜底：测试会用 __new__ 绕过 __init__
    # 造适配器，没有实例属性时也不能抛 AttributeError。
    uia = None

    def progress(self):
        """0..1 的滚动进度；拿不到真值返回 None（提示框画成滚动条纹）。

        带滚动条的控件用 nPos 相对「可滚动的最大位置」的比例；
        wheel 通道用 UIA 的 VerticalScrollPercent。两边都没有就返回 None，
        绝不靠猜 —— 提示框会诚实地画成滚动条纹。
        """
        if self.uia:
            try:
                return self.uia.progress()
            except Exception:
                return None
        if self.kind != "vscroll" or not self.target:
            return None
        try:
            si = SCROLLINFO()
            si.cbSize = ctypes.sizeof(SCROLLINFO)
            si.fMask = SIF_RANGE | SIF_PAGE | SIF_POS
            if not user32.GetScrollInfo(self.target, SB_VERT,
                                        ctypes.byref(si)):
                return None
            span = (si.nMax - si.nMin) - (si.nPage - 1)
            if span <= 0:
                return None
            return max(0.0, min(1.0, float(si.nPos - si.nMin) / span))
        except Exception:
            return None

    def close(self):
        """长截图结束：务必卸载钩子，否则全局键盘会被一直拦截。"""
        self.hook.uninstall()
        if self.uia:
            try:
                self.uia.close()
            except Exception:
                pass
            self.uia = None

    # -------------------------------------------------- 抓帧
    def _covered(self):
        """截图区中心现在是不是被别的窗口盖住了。

        BitBlt 抓的是**屏幕像素**：长截图跑几十秒，中间只要有别的窗口盖到
        截图区上，抓回来的就是别人的内容——后面无论怎么量位移都对不上，
        只会得到一个「无法确认对齐」的假失败（真机实测：抓到了另一个应用的
        页面，右侧还露着几行正文）。
        """
        try:
            top = user32.WindowFromPoint(POINT(self.cx, self.cy))
        except Exception:
            return False
        if not top:
            return True
        if top == self.target:
            return False
        try:
            return (user32.GetAncestor(top, 2)
                    != (user32.GetAncestor(self.target, 2) or self.target))
        except Exception:
            return False

    def _uncover(self, tries=5):
        """把目标窗口拉回前台；仍然被盖住就返回 False。"""
        holder = None
        try:
            holder = user32.GetAncestor(self.target, 2) or self.target
        except Exception:
            holder = self.target
        for i in range(max(1, tries)):
            try:
                if user32.IsIconic(holder):
                    user32.ShowWindow(holder, SW_RESTORE)
                force_foreground(holder)
            except Exception:
                pass
            self.sleep(0.15 + 0.1 * i)
            if not self._covered():
                return True
        return False

    def grab(self):
        if self._covered():
            if not self._uncover():
                log("long grab aborted: capture area is covered by another window")
                return None
        x, y, w, h = self.rect
        gx, gy, gw, gh = self.ox, self.oy, w, h
        vx, vy = self.app.vx, self.app.vy
        vw, vh = self.app.vw, self.app.vh
        if gx < vx:
            gw -= (vx - gx)
            gx = vx
        if gy < vy:
            gh -= (vy - gy)
            gy = vy
        if gx + gw > vx + vw:
            gw = vx + vw - gx
        if gy + gh > vy + vh:
            gh = vy + vh - gy
        if gw < 32 or gh < 32:
            return None
        cur = grab_rect_gdi(gx, gy, gw, gh)
        if cur is None:
            try:
                shot = ImageGrab.grab(all_screens=True).convert("RGB")
                cur = shot.crop((gx, gy, gx + gw, gy + gh))
            except Exception:
                return None
        if (gw, gh) != (w, h):
            # 有一部分在屏幕外：补齐成原尺寸，后续坐标才对得上
            pad = Image.new("RGB", (w, h), (0, 0, 0))
            pad.paste(cur, (gx - self.ox, gy - self.oy))
            cur = pad
        if self._first:
            self._first = False
            try:
                lo, hi = cur.convert("L").getextrema()
                self.black = hi <= 6
            except Exception:
                pass
        return cur

    # -------------------------------------------------- 滚动
    def scroll(self, d, n):
        """滚 n 个单位：vscroll 通道一条 = 一行，wheel 通道一格 = 约 3 行。"""
        if self.kind == "wheel":
            self._wheel(d, n)
            return
        vk = SB_LINEDOWN if d > 0 else SB_LINEUP
        res = ctypes.c_size_t(0)
        for _ in range(max(1, n)):
            try:
                user32.SendMessageTimeoutW(self.target, WM_VSCROLL, vk, 0,
                                           SMTO_ABORTIFHUNG, 80,
                                           ctypes.byref(res))
            except Exception:
                break

    def _wheel(self, d, n):
        """真实滚轮注入（Chromium/CEF 只认这个）。

        一次塞太多格会被应用合并掉，所以按 ≤3 格分批发；光标先挪到窗口中间
        （滚轮是发给光标下的窗口的），滚完放回原处，不干扰用户手上的鼠标。
        """
        pt = POINT()
        try:
            user32.GetCursorPos(ctypes.byref(pt))
        except Exception:
            pt.x = pt.y = 0
        try:
            user32.SetCursorPos(self.cx, self.cy)
        except Exception:
            pass
        unit = -120 if d > 0 else 120
        left = max(1, n)
        while left > 0:
            k = min(left, 3)
            try:
                user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0,
                                   (unit * k) & 0xFFFFFFFF, 0)
            except Exception:
                break
            left -= k
            if left:
                time.sleep(0.02)
        try:
            user32.SetCursorPos(pt.x, pt.y)
        except Exception:
            pass

    # -------------------------------------------------- 提示条
    def status(self, text, progress=None):
        self.app._update_long_frame(self.frame, self.rect, text, self.side,
                                    progress)

    # -------------------------------------------------- 按键
    def _edge(self, vk, now, gap=0.32):
        # 键盘事件已被钩子吞掉，GetAsyncKeyState 读不到可靠状态，
        # 改从钩子记录的按下事件里消费。
        if not self.hook.take(vk):
            return False
        if now - self._edge_at.get(vk, 0.0) <= gap:
            return False
        self._edge_at[vk] = now
        return True

    def _pump(self):
        msg = MSG()
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
            if not msg.hwnd:
                if msg.message == WM_HOTKEY:
                    if int(msg.wParam) == 1:
                        if self.gate is None or self.gate():
                            self._finish = True
                    else:
                        self.app._on_hotkey(int(msg.wParam))
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def poll(self):
        self._pump()
        now = time.time()
        # 点提示框上的「取消」按钮 = 按 Esc。放在最前面：点下去立刻生效，
        # 不必等这一轮滚动/抓帧跑完。
        if getattr(self.app, "_long_cancel", False):
            return "esc"
        if self._finish:
            self._finish = False
            if self.gate is None or self.gate():
                return "enter"

        # Enter/Esc 点按即生效，无任何保护延迟——用户要的是完全即时的响应。
        # _edge 自带 0.32s 防重复：按住不放只报一次，松开再按才算下一次。
        if self._edge(VK_ESCAPE, now):
            return "esc"
        if self._edge(VK_RETURN, now):
            return "enter"

        # 方向由用户按的键决定：↓/PgDn 向下，↑/PgUp 向上。
        # 边沿触发（按一下算一次），避免按住不放时重复启动。
        for ev, keys in (("down", (VK_DOWN, VK_NEXT)),
                         ("up", (VK_UP, VK_PRIOR))):
            for vk in keys:
                if self._edge(vk, now):
                    return ev
        return None

    def sleep(self, sec):
        time.sleep(sec)


class SnipApp(object):
    CLS = "SnipToolWindowClass"
    CLS_DLG = "SnipToolSettingsClass"
    WND_TITLE = "SnipTool"
    WND_TRAY = "SnipToolTray"
    WND_OVERLAY = "SnipToolOverlay"

    def __init__(self):
        self.hwnd = None
        self.toast_hwnd = None
        self.toast_deadline = 0.0
        self.tray_hwnd = None
        self.tray_watch_hwnd = None      # 监听 TaskbarCreated 的顶层隐藏窗口
        self.tray_watch_msg = 0          # RegisterWindowMessage("TaskbarCreated")
        self.tray_readd_at = 0.0         # 下次重试 NIM_ADD 的时间
        self.tray_readd_tries = 0
        self.tray_added = False
        self.nid = None
        self.hicon = None
        # 选区界面的图层窗口表。看门狗每轮主循环都要读它，必须在 __init__
        # 里就初始化——否则第一次访问就抛 AttributeError，主循环直接瘫痪
        # （曾经真的发生过：热键和截图全部失效）。
        self._ov = {}
        # 选区状态同理：以前只在 start_capture 里赋值，但主循环的渲染/看门狗
        # 路径、以及任何提前退出的分支都可能读到它们。
        self.sel = None
        self.sel_kind = ""
        self.tb_hover = None
        self.drag_kind = None
        self.drag_sel0 = None
        self.drag_start = None
        self.cls_registered = False
        self.hotkey_snip = None
        self.hotkey_quit = None

        self.cfg = load_config()
        self.save_dir = self.cfg["save_dir"]
        self.hotkey_mods = self.cfg["hotkey_mods"]
        self.hotkey_vk = self.cfg["hotkey_vk"]
        # 长截图还在打磨，允许用户在设置里整个关掉：关了之后工具条只剩
        # 复制/保存，空格和方向键也不再进入长截图，避免踩到边界问题。
        self.long_enabled = self.cfg.get("long_enabled", True)
        self.magnifier = bool(self.cfg.get("magnifier", True))
        self.theme = resolve_theme(self.cfg)
        self.pal = THEMES.get(self.theme, THEMES["dark"])
        self.diag_verbose = bool(self.cfg.get("diag_verbose"))
        self._diag_busy = False

        self.hdc_screen = None
        self.hcursor = None
        self.hfont = None
        self.dlg_hwnd = None
        self.dlg_ctls = {}
        self.capturing = False
        self.pending_mods = 0
        self.pending_vk = 0
        self.wndproc = WNDPROC(self._handle)

        self.full = None
        self.dark = None
        self._prev_rects = []      # 上一帧画过的区域（下一帧要重画）
        self._frame = None         # 持久工作帧（避免每帧整屏拷贝）
        self._elem_cache = {}      # 标签/提示条/工具条的位图缓存
        self.start_pt = None
        self.cur_pt = None
        self.mouse_pt = None       # 最近一次鼠标位置（位图坐标），放大镜/微调用
        self._mag_key = None       # 放大镜当前画的是哪个点，避免同点重画
        self.dragging = False
        self.need_render = False
        self.last_render = 0.0
        self.action = None
        self.vx = self.vy = 0
        self.vw = self.vh = 0

        self.hover = None            # (hwnd, rect, title, cls)
        self.hover_rect = None       # 屏幕坐标 (x1, y1, x2, y2)
        self.press_pt = None
        self.drag_mode = False
        self.hint_note = None
        self.hint_note_until = 0.0
        self.long_job = None
        self.long_frame_hwnd = None
        self._long_cancel = False     # 点「取消」按钮 = 等价于按 Esc
        self._long_btn_rect = None    # 取消按钮的屏幕矩形 (x, y, w, h)
        self._long_btn_hover = False
        self._long_frame_state = None  # 上一次画提示框的参数，按钮悬停变化时重画用
        # Toast：正在显示的一条 + 排队中的若干条
        self._toast_q = []
        self._toast_cur = None
        # 长截图待确认框：屏幕坐标 (x, y, w, h)；pending 里存滚动目标。
        # 用户拖过框就置 long_edited，表示「框由人来定」，框内不再自动找固定栏。
        self.long_rect = None
        self.long_pending = None
        self.long_edited = False
        self.long_prefill = None

        self._dib_size = None
        self._dib_bmp = None
        self._dib_dc = None
        self._dib_bits = None
        self._dib_old = None

    @property
    def hotkey_label(self):
        return hotkey_label(self.hotkey_mods, self.hotkey_vk)

    # ------------------------------------------------------------ 初始化
    def setup(self):
        hinst = kernel32.GetModuleHandleW(None)
        specs = ((self.CLS, None), (self.CLS_DLG, wintypes.HBRUSH(COLOR_BTNFACE + 1)))
        for cls_name, bg in specs:
            wc = WNDCLASSEX()
            wc.cbSize = ctypes.sizeof(WNDCLASSEX)
            wc.style = 0
            wc.lpfnWndProc = self.wndproc
            wc.hInstance = hinst
            wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
            wc.hbrBackground = bg
            wc.lpszClassName = cls_name
            if not user32.RegisterClassExW(ctypes.byref(wc)):
                err = ctypes.get_last_error()
                log("RegisterClassEx failed for %s: %s" % (cls_name, err))
                raise OSError("RegisterClassEx failed %s" % err)
        self.cls_registered = True

        self.hcursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_CROSS))
        self.hdc_screen = user32.GetDC(None)
        self.hfont = gdi32.CreateFontW(
            -15, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET,
            0, 0, CLEARTYPE_QUALITY, 0, "Microsoft YaHei UI",
        )
        if not self.hfont:
            self.hfont = gdi32.CreateFontW(
                -15, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET,
                0, 0, CLEARTYPE_QUALITY, 0, "Segoe UI",
            )
        self._update_metrics()

    def _update_metrics(self):
        gsm = user32.GetSystemMetrics
        self.vx = gsm(SM_XVIRTUALSCREEN)
        self.vy = gsm(SM_YVIRTUALSCREEN)
        self.vw = gsm(SM_CXVIRTUALSCREEN)
        self.vh = gsm(SM_CYVIRTUALSCREEN)
        if self.vw <= 0 or self.vh <= 0:
            self.vx = self.vy = 0
            self.vw = gsm(SM_CXSCREEN)
            self.vh = gsm(SM_CYSCREEN)

    def register_hotkeys(self):
        """按配置注册快捷键；被占用时回退到内置组合。"""
        mods, vk = self.hotkey_mods, self.hotkey_vk
        if user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk):
            self.hotkey_snip = 1
            log("hotkey registered: %s" % hotkey_label(mods, vk))
        else:
            log("hotkey busy: %s (err=%s)"
                % (hotkey_label(mods, vk), ctypes.get_last_error()))
            fallbacks = [
                (MOD_CONTROL | MOD_ALT, VK_A),
                (MOD_CONTROL | MOD_ALT, 0x53),
                (MOD_CONTROL | MOD_SHIFT, VK_A),
                (MOD_CONTROL | MOD_ALT, 0x58),
            ]
            for m, v in fallbacks:
                if (m, v) == (mods, vk):
                    continue
                if user32.RegisterHotKey(None, 1, m | MOD_NOREPEAT, v):
                    self.hotkey_snip = 1
                    self.hotkey_mods, self.hotkey_vk = m, v
                    log("fallback hotkey: %s" % hotkey_label(m, v))
                    break
        if user32.RegisterHotKey(
                None, 2, MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_Q):
            self.hotkey_quit = 2

    def _apply_hotkey(self, mods, vk):
        """尝试切换到新热键，失败则恢复旧的。"""
        old_mods, old_vk = self.hotkey_mods, self.hotkey_vk
        if self.hotkey_snip:
            user32.UnregisterHotKey(None, 1)
            self.hotkey_snip = None
        if user32.RegisterHotKey(None, 1, mods | MOD_NOREPEAT, vk):
            self.hotkey_snip = 1
            self.hotkey_mods, self.hotkey_vk = mods, vk
            log("hotkey changed: %s" % hotkey_label(mods, vk))
            return True
        # 回滚
        if user32.RegisterHotKey(None, 1, old_mods | MOD_NOREPEAT, old_vk):
            self.hotkey_snip = 1
        log("hotkey change failed: %s (err=%s)"
            % (hotkey_label(mods, vk), ctypes.get_last_error()))
        return False

    # ------------------------------------------------------------ 窗口
    def _create_window(self, w, h, x, y, ex_style, cursor,
                       style=WS_POPUP, parent=None, title=None, cls=None):
        if title is None:
            title = self.WND_TITLE
        hwnd = user32.CreateWindowExW(
            ex_style, cls or self.CLS, title, style,
            x, y, w, h, parent, None, kernel32.GetModuleHandleW(None), None,
        )
        if not hwnd:
            log("CreateWindowEx failed: %s" % ctypes.get_last_error())
        return hwnd

    # ------------------------------------------------------------ 托盘图标
    def _load_tray_icon(self):
        large = wintypes.HICON()
        small = wintypes.HICON()
        sources = []
        if FROZEN:
            sources.append(sys.executable)
        sources.append(r"C:\Windows\System32\SnippingTool.exe")
        sources.append(r"C:\Windows\System32\imageres.dll")
        for src in sources:
            try:
                n = shell32.ExtractIconExW(
                    src, 0, ctypes.byref(large), ctypes.byref(small), 1
                )
            except Exception:
                n = 0
            if n and small.value:
                return small
            if n and large.value:
                return large
        return user32.LoadIconW(None, ctypes.c_void_p(IDI_ARROW))

    def setup_tray(self):
        self.hicon = self._load_tray_icon()
        self.tray_hwnd = self._create_window(
            0, 0, 0, 0, 0, None,
            style=0, parent=wintypes.HWND(HWND_MESSAGE), title=self.WND_TRAY,
        )
        if not self.tray_hwnd:
            log("tray window create failed")
            return

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.tray_hwnd
        nid.uID = TRAY_ID
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = T("tray_tip", hk=self.hotkey_label)
        self.nid = nid
        if shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid)):
            self.tray_added = True
            log("tray icon added, tip=%s" % nid.szTip)
        else:
            log("Shell_NotifyIcon ADD failed: %s" % ctypes.get_last_error())
        self._setup_tray_watch()

    # ------------------------------------------------------------ 托盘自愈
    def _setup_tray_watch(self):
        """建一个顶层隐藏窗口监听 TaskbarCreated。

        为什么不能直接在托盘窗口上监听：TaskbarCreated 是**广播**消息，而托盘
        窗口是 HWND_MESSAGE 的 message-only 窗口——实测（.tools/probe_taskbar.py）
        广播消息根本送不到 message-only 窗口，只有顶层窗口能收到。所以这里必须
        另建一个不显示、不进任务栏的顶层窗口专门收这条消息。
        """
        if self.tray_watch_hwnd:
            return
        try:
            self.tray_watch_msg = user32.RegisterWindowMessageW("TaskbarCreated")
        except Exception:
            log("RegisterWindowMessage(TaskbarCreated) failed")
            return
        if not self.tray_watch_msg:
            return
        # WS_EX_TOOLWINDOW：不进任务栏；不传 WS_VISIBLE：始终隐藏
        hwnd = user32.CreateWindowExW(
            WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, self.CLS, self.WND_TRAY + "Watch",
            WS_POPUP, 0, 0, 1, 1, None, None,
            kernel32.GetModuleHandleW(None), None,
        )
        if not hwnd:
            log("tray watch window create failed: %s" % ctypes.get_last_error())
            return
        self.tray_watch_hwnd = hwnd
        log("tray watch window ready, TaskbarCreated=0x%04X"
            % self.tray_watch_msg)

    def _readd_tray(self):
        """explorer 重启后重新挂上图标。

        必须用 NIM_ADD：explorer 进程重启后它那边的图标记录已经全没了，
        NIM_MODIFY 只会静默失败（返回成功但图标不出现）。

        先 NIM_DELETE 再 NIM_ADD：同一个 (hWnd, uID) 重复 ADD 会返回 E_FAIL
        （实测错误码 -2147467259）。explorer 重启后旧记录通常已经失效，
        DELETE 会失败但无害；而在图标其实还活着的边界情况下（任务栏只是
        重建了一次通知区），先删后加才能保证成功。
        """
        if not self.tray_hwnd or not self.nid:
            return False
        try:
            self.nid.hWnd = self.tray_hwnd
            self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            self.nid.hIcon = self.hicon
            self.nid.szTip = T("tray_tip", hk=self.hotkey_label)
            # 先删一次：失败无所谓（记录可能已经随 explorer 一起没了）
            try:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
            except Exception:
                pass
            if shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid)):
                self.tray_added = True
                self.tray_readd_tries = 0
                log("tray icon re-added after taskbar restart")
                return True
            log("tray re-add failed: %s" % ctypes.get_last_error())
            return False
        except Exception:
            log("tray re-add error:\n" + traceback.format_exc())
            return False

    def _on_taskbar_created(self):
        """收到 TaskbarCreated：图标已经失效，立刻重建并安排重试。"""
        log("TaskbarCreated received, re-adding tray icon")
        self.tray_added = False          # 旧图标在新 explorer 里已不存在
        self._readd_tray()
        # explorer 刚起来时 Shell 可能还没准备好，ADD 会失败；安排几次重试
        self.tray_readd_tries = 0
        self.tray_readd_at = time.time() + 1.0

    def _poll_tray_readd(self):
        """主循环里调用：到点且图标还没回来就重试，最多 5 次。"""
        if not self.tray_readd_at or self.tray_added:
            self.tray_readd_at = 0.0
            return
        if time.time() < self.tray_readd_at:
            return
        if self.tray_readd_tries >= 5:
            log("tray re-add gave up after 5 tries")
            self.tray_readd_at = 0.0
            return
        self.tray_readd_tries += 1
        self.tray_readd_at = 0.0
        if not self._readd_tray():
            self.tray_readd_at = time.time() + 1.0

    def _update_tray_tip(self):
        if not self.tray_added or not self.nid:
            return
        self.nid.szTip = T("tray_tip", hk=self.hotkey_label)
        self.nid.uFlags = NIF_TIP
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))

    def _show_tray_menu(self):
        menu = user32.CreatePopupMenu()
        if not menu:
            return
        cmd = 0
        try:
            user32.AppendMenuW(menu, MF_STRING, CMD_SNIP,
                               T("menu_snip", hk=self.hotkey_label))
            user32.AppendMenuW(menu, MF_STRING, CMD_FOLDER, T("menu_folder"))
            user32.AppendMenuW(menu, MF_STRING, CMD_SETTINGS, T("menu_settings"))
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, T("menu_exit"))
            user32.SetMenuDefaultItem(menu, CMD_SNIP, 0)

            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self.tray_hwnd)
            cmd = user32.TrackPopupMenu(
                menu, TPM_RIGHTBUTTON | TPM_RETURNCMD,
                pt.x, pt.y, 0, self.tray_hwnd, None,
            )
            user32.PostMessageW(self.tray_hwnd, 0, 0, 0)
        finally:
            user32.DestroyMenu(menu)

        if cmd == CMD_SNIP:
            self.start_capture()
        elif cmd == CMD_FOLDER:
            try:
                os.makedirs(self.save_dir, exist_ok=True)
                os.startfile(self.save_dir)
            except Exception:
                log(traceback.format_exc())
        elif cmd == CMD_SETTINGS:
            self.open_settings()
        elif cmd == CMD_QUIT:
            self.quit()

    def _remove_tray(self):
        if self.tray_added and self.nid:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
            self.tray_added = False
        if self.tray_watch_hwnd:
            try:
                user32.DestroyWindow(self.tray_watch_hwnd)
            except Exception:
                pass
            self.tray_watch_hwnd = None

    # ------------------------------------------------------------ 设置窗口
    def _make_dlg_font(self, scale):
        """对话框字体按实际采用的缩放系数放大：进程是 per-monitor aware，
        Windows 不替我们缩放；放不下时 scale 会比 dpi/96 小，字体要跟着走。"""
        h = max(11, int(round(15 * float(scale))))
        for face in ("Microsoft YaHei UI", "Segoe UI"):
            f = gdi32.CreateFontW(-h, 0, 0, 0, FW_NORMAL, 0, 0, 0,
                                  DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY,
                                  0, face)
            if f:
                return f
        return None

    def _mk_ctl(self, parent, cls, text, style, x, y, w, h, cid):
        ctl = user32.CreateWindowExW(
            0, cls, text, WS_CHILD | WS_VISIBLE | style,
            x, y, w, h, parent, wintypes.HMENU(cid),
            kernel32.GetModuleHandleW(None), None,
        )
        if ctl:
            self.dlg_ctls[cid] = ctl
            font = getattr(self, "dlg_font", None) or self.hfont
            if font:
                user32.SendMessageW(ctl, WM_SETFONT, wintypes.WPARAM(font), 1)
        return ctl

    def open_settings(self, dpi=None):
        if self.dlg_hwnd and user32.IsWindow(self.dlg_hwnd):
            user32.SetForegroundWindow(self.dlg_hwnd)
            return

        self._refresh_theme()
        dpi = int(dpi) if dpi else primary_dpi()
        wx, wy, ww0, wh0 = work_area()
        cw, ch, rects = settings_layout(dpi, ww0, wh0)
        rect = wintypes.RECT(0, 0, cw, ch)
        style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU
        try:
            user32.AdjustWindowRectExForDpi(ctypes.byref(rect), style, False,
                                            0, dpi)
        except Exception:
            user32.AdjustWindowRect(ctypes.byref(rect), style, False)
        ww = rect.right - rect.left
        wh = rect.bottom - rect.top
        x = wx + max(0, (ww0 - ww) // 2)
        y = wy + max(0, (wh0 - wh) // 2)

        self.capturing = False
        self.pending_mods = self.hotkey_mods
        self.pending_vk = self.hotkey_vk
        self.dlg_ctls = {}

        hwnd = self._create_window(
            ww, wh, x, y, 0, None, style=style,
            title=T("dlg_title") + " - " + T("app"), cls=self.CLS_DLG,
        )
        if not hwnd:
            return
        self.dlg_hwnd = hwnd
        self.dlg_dpi = dpi
        self.dlg_font = self._make_dlg_font(settings_scale(dpi, ww0, wh0))

        def ctl(cid, cls, text, bits):
            x0, y0, w0, h0 = rects[cid]
            return self._mk_ctl(hwnd, cls, text, bits, x0, y0, w0, h0, cid)

        ctl(IDC_LBL_DIR, "STATIC", T("dlg_save_dir"), SS_LEFT)
        ctl(IDC_PATH, "EDIT", self.save_dir,
            WS_BORDER | ES_AUTOHSCROLL | WS_TABSTOP)
        ctl(IDC_BROWSE, "BUTTON", T("dlg_browse"),
            BS_PUSHBUTTON | WS_TABSTOP)
        ctl(IDC_LBL_HK, "STATIC", T("dlg_hotkey"), SS_LEFT)
        ctl(IDC_HOTKEY, "BUTTON",
            hotkey_label(self.pending_mods, self.pending_vk),
            BS_PUSHBUTTON | WS_TABSTOP)
        ctl(IDC_HINT, "STATIC", T("dlg_hint"), SS_LEFT)

        # 长截图开关：它还是实验性功能，遇到不合适的页面可以直接关掉，
        # 关掉后工具条不再出现 ↓/↑，空格和方向键也不再进入长截图。
        cb = ctl(IDC_LONG, "BUTTON", T("dlg_long"),
                 BS_AUTOCHECKBOX | WS_TABSTOP)
        if cb:
            user32.SendMessageW(
                cb, BM_SETCHECK,
                wintypes.WPARAM(BST_CHECKED if self.long_enabled
                                else BST_UNCHECKED), 0)

        # 主题：三态复选框（勾选=深色 / 未勾=浅色 / 半选=跟随系统）
        tcfg = str(self.cfg.get("theme", "auto")).strip().lower()
        tstate = (BST_CHECKED if tcfg == "dark"
                  else (BST_UNCHECKED if tcfg == "light" else BST_INDETERMINATE))
        tb = ctl(IDC_THEME, "BUTTON", T("dlg_theme"),
                 BS_AUTO3STATE | WS_TABSTOP)
        if tb:
            user32.SendMessageW(tb, BM_SETCHECK, wintypes.WPARAM(tstate), 0)

        # 诊断：详细日志是隐私相关开关，说明必须常驻在复选框下面，
        # 不能只放在 tooltip 里——用户看完复选框就得知道后果。
        cb2 = ctl(IDC_DIAG, "BUTTON", T("dlg_diag"),
                  BS_AUTOCHECKBOX | WS_TABSTOP)
        if cb2:
            user32.SendMessageW(
                cb2, BM_SETCHECK,
                wintypes.WPARAM(BST_CHECKED if self.diag_verbose
                                else BST_UNCHECKED), 0)
        ctl(IDC_DIAG_HINT, "STATIC", T("dlg_diag_hint"), SS_LEFT)
        ctl(IDC_DIAG_EXPORT, "BUTTON", T("dlg_diag_export"),
            BS_PUSHBUTTON | WS_TABSTOP)
        ctl(IDC_OK, "BUTTON", T("dlg_ok"), BS_DEFPUSHBUTTON | WS_TABSTOP)
        ctl(IDC_CANCEL, "BUTTON", T("dlg_cancel"),
            BS_PUSHBUTTON | WS_TABSTOP)

        user32.ShowWindow(hwnd, SW_SHOWNORMAL)
        user32.SetForegroundWindow(hwnd)

    def _dlg_refresh_hotkey(self):
        ctl = self.dlg_ctls.get(IDC_HOTKEY)
        if ctl:
            user32.SetWindowTextW(
                ctl, hotkey_label(self.pending_mods, self.pending_vk))

    def _dlg_set_path(self, path):
        ctl = self.dlg_ctls.get(IDC_PATH)
        if ctl:
            user32.SetWindowTextW(ctl, path)

    def _dlg_browse(self):
        """选文件夹。用新样式对话框；失败退回老样式，全程不让异常静默吞掉。"""
        flags_list = [
            BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX,
            BIF_RETURNONLYFSDIRS | BIF_EDITBOX,
        ]
        # BIF_NEWDIALOGSTYLE 要求本线程初始化过 COM，没初始化会直接返回
        # NULL（还是“没反应”）。这里临时初始化，只有自己初始化成功才配对释放。
        hr = ole32.OleInitialize(None)
        try:
            for flags in flags_list:
                name_buf = ctypes.create_unicode_buffer(260)
                bi = BROWSEINFOW()
                bi.hwndOwner = self.dlg_hwnd
                bi.pszDisplayName = ctypes.cast(
                    name_buf, ctypes.POINTER(ctypes.c_wchar))
                bi.lpszTitle = T("dlg_save_dir")
                bi.ulFlags = flags
                pidl, showed = run_watching_dialogs(
                    lambda: shell32.SHBrowseForFolderW(ctypes.byref(bi)))
                if not pidl:
                    log("browse empty flags=0x%x shown=%s err=%s"
                        % (flags, showed, ctypes.get_last_error()))
                    # 用户自己点了取消就到此为止，不然会立刻又弹一个；
                    # 只有对话框压根没出现（多半是新样式不受支持）才换样式重试。
                    if showed:
                        return
                    continue
                try:
                    path = ctypes.create_unicode_buffer(520)
                    if shell32.SHGetPathFromIDListW(pidl, path) and path.value:
                        self._dlg_set_path(path.value)
                        log("browse -> %s" % _safe_path(path.value))
                        return
                finally:
                    ole32.CoTaskMemFree(pidl)
                return
        except Exception:
            log("browse failed:\n" + traceback.format_exc())
            self.show_toast(T("dlg_bad_dir"), 2.4)
        finally:
            if hr == 0:                     # S_OK：本线程由我初始化
                ole32.OleUninitialize()

    def _dlg_ok(self):
        ctl = self.dlg_ctls.get(IDC_PATH)
        n = user32.GetWindowTextLengthW(ctl) if ctl else 0
        buf = ctypes.create_unicode_buffer(n + 2)
        if ctl:
            user32.GetWindowTextW(ctl, buf, n + 2)
        path = buf.value.strip().strip('"')
        if not path:
            self.show_toast(T("dlg_bad_dir"), 2.4)
            return
        try:
            os.makedirs(path, exist_ok=True)
        except Exception:
            self.show_toast(T("dlg_bad_dir"), 2.4)
            return

        if (self.pending_mods, self.pending_vk) != (self.hotkey_mods, self.hotkey_vk):
            if not self._apply_hotkey(self.pending_mods, self.pending_vk):
                self.show_toast(T("dlg_busy"), 2.8)
                return

        self.save_dir = path
        self.cfg["save_dir"] = path
        self.cfg["hotkey_mods"] = self.hotkey_mods
        self.cfg["hotkey_vk"] = self.hotkey_vk
        self.long_enabled = self._dlg_check(IDC_LONG, self.long_enabled)
        self.cfg["long_enabled"] = self.long_enabled

        # 主题：三态（勾选=深色 / 未勾=浅色 / 半选=跟随系统）
        st = self._dlg_state(IDC_THEME, BST_INDETERMINATE)
        self.cfg["theme"] = ("dark" if st == BST_CHECKED
                             else ("light" if st == BST_UNCHECKED else "auto"))
        self._refresh_theme()

        # 详细诊断：从关到开必须先二次确认（默认按钮是「取消」），
        # 确认过一次后不再打扰，只给 toast。
        want_verbose = self._dlg_check(IDC_DIAG, self.diag_verbose)
        if want_verbose and not self.diag_verbose:
            if not self.cfg.get("diag_ack"):
                if not self._confirm_verbose():
                    return                      # 用户反悔：窗口留着，不改配置
                self.cfg["diag_ack"] = 1
            self._set_diag_verbose(True)
            self.show_toast(T("toast_diag_on"), 3.6, level="warn")
        elif not want_verbose and self.diag_verbose:
            self._set_diag_verbose(False)
            self.show_toast(T("toast_diag_off"), 2.6)

        save_config(self.cfg)
        self._update_tray_tip()
        log("settings saved: dir=%s hotkey=%s long=%s verbose=%s"
            % (_safe_path(path), self.hotkey_label, self.long_enabled,
               self.diag_verbose))
        self._dlg_close()
        self.show_toast(T("toast_ready", hk=self.hotkey_label), 2.0)

    def _dlg_check(self, cid, default):
        ctl = self.dlg_ctls.get(cid)
        if not ctl:
            return default
        r = user32.SendMessageW(ctl, BM_GETCHECK, 0, 0)
        return int(r or 0) == BST_CHECKED

    def _dlg_state(self, cid, default):
        """三态复选框的原始状态（0 未勾 / 1 勾选 / 2 半选）。"""
        ctl = self.dlg_ctls.get(cid)
        if not ctl:
            return default
        r = user32.SendMessageW(ctl, BM_GETCHECK, 0, 0)
        return int(r or 0)

    def _set_diag_verbose(self, v):
        global VERBOSE
        VERBOSE = bool(v)
        self.diag_verbose = bool(v)
        self.cfg["diag_verbose"] = bool(v)
        self.cfg["diag_verbose_ts"] = int(time.time()) if v else 0
        log("verbose diag %s" % ("ON: window titles will be logged"
                                 if v else "OFF"))

    def _confirm_verbose(self):
        """首次开启详细诊断的二次确认。默认按钮是「取消」，防误触。"""
        MB_OKCANCEL = 0x00000001
        MB_ICONWARNING = 0x00000030
        MB_DEFBUTTON2 = 0x00000100
        try:
            r = user32.MessageBoxW(
                self.dlg_hwnd, T("dlg_diag_confirm"),
                T("dlg_diag_confirm_title"),
                MB_OKCANCEL | MB_ICONWARNING | MB_DEFBUTTON2)
            return int(r) == 1             # IDOK
        except Exception:
            log("confirm verbose failed://n" + traceback.format_exc())
            return False

    def _dlg_export(self):
        """导出诊断包。同步执行（<200ms），期间禁用按钮防连点。"""
        if self._diag_busy:
            return
        btn = self.dlg_ctls.get(IDC_DIAG_EXPORT)
        self._diag_busy = True
        if btn:
            user32.EnableWindow(btn, False)
            user32.SetWindowTextW(btn, T("dlg_diag_working"))
        path, why = "", "fail"
        try:
            path, why = export_diagnostics(self)
        except Exception:
            log("export diagnostics error://n" + traceback.format_exc())
        finally:
            self._diag_busy = False
            if btn and user32.IsWindow(btn):
                user32.EnableWindow(btn, True)
                user32.SetWindowTextW(btn, T("dlg_diag_export"))
        if why == "ok":
            self.show_toast(T("diag_ok", name=os.path.basename(path)),
                            4.2, level="ok")
        elif why == "fallback":
            self.show_toast(T("diag_fallback",
                              dir=os.path.dirname(path)), 5.0, level="warn")
            try:
                os.startfile(os.path.dirname(path))
            except Exception:
                pass
        else:
            self.show_toast(T("diag_fail"), 3.0, level="fail")

    def _dlg_close(self):
        self.capturing = False
        hwnd = self.dlg_hwnd
        self.dlg_hwnd = None
        self.dlg_ctls = {}
        f = getattr(self, "dlg_font", None)
        self.dlg_font = None
        if hwnd and user32.IsWindow(hwnd):
            user32.DestroyWindow(hwnd)
        if f:
            try:
                gdi32.DeleteObject(f)
            except Exception:
                pass

    def _dlg_on_command(self, cid):
        if cid == IDC_BROWSE:
            try:
                self._dlg_browse()
            except Exception:
                log("dlg browse error:\n" + traceback.format_exc())
                self.show_toast(T("dlg_bad_dir"), 2.4)
        elif cid == IDC_HOTKEY:
            self.capturing = True
            self.pending_mods = 0
            self.pending_vk = 0
            ctl = self.dlg_ctls.get(IDC_HOTKEY)
            if ctl:
                user32.SetWindowTextW(ctl, T("dlg_waiting"))
            user32.SetFocus(self.dlg_hwnd)
        elif cid == IDC_OK:
            try:
                self._dlg_ok()
            except Exception:
                log("dlg ok error:\n" + traceback.format_exc())
                self.show_toast(T("dlg_bad_dir"), 2.4)
        elif cid == IDC_DIAG_EXPORT:
            try:
                self._dlg_export()
            except Exception:
                log("dlg export error:\n" + traceback.format_exc())
                self.show_toast(T("diag_fail"), 3.0, level="fail")
        elif cid == IDC_CANCEL:
            self._dlg_close()

    def _dlg_on_key(self, vk):
        if not self.capturing:
            return False
        if vk in (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN):
            return True
        mods = 0
        if user32.GetKeyState(VK_CONTROL) & 0x8000:
            mods |= MOD_CONTROL
        if user32.GetKeyState(VK_MENU) & 0x8000:
            mods |= MOD_ALT
        if user32.GetKeyState(VK_SHIFT) & 0x8000:
            mods |= MOD_SHIFT
        if (user32.GetKeyState(VK_LWIN) & 0x8000) or \
                (user32.GetKeyState(VK_RWIN) & 0x8000):
            mods |= MOD_WIN
        if mods == 0:
            self.show_toast(T("dlg_need_mod"), 2.6)
            return True
        self.pending_mods = mods
        self.pending_vk = vk
        self.capturing = False
        self._dlg_refresh_hotkey()
        user32.SetFocus(self.dlg_hwnd)
        return True

    def _paint(self, hwnd, img, x, y, dirty=None, alpha=255):
        """把 img 贴到分层窗口上。

        dirty 是「这一帧需要重画的矩形列表」：只转换并写入这些区域，其余
        部分沿用 DIB 里上一帧的内容。整屏 RGBA→BGRA 转换在 1080p 下要
        15ms（3840 宽的双屏 31ms），是拖框卡顿的最大来源；只转脏区之后
        同样一帧只要 1~2ms。dirty=None 表示整屏重画（窗口刚建好时用）。

        alpha 是整窗不透明度（0..255），给 Toast 淡入淡出用：走 ULW 的全局
        alpha，不碰 SetLayeredWindowAttributes——两者混用会让后续的
        UpdateLayeredWindow 直接失败。
        """
        w, h = img.size
        fresh = self._dib_size != (w, h)
        if fresh:
            self._release_dib()
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = w
            bmi.bmiHeader.biHeight = -h
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            bits = ctypes.c_void_p()
            hbmp = gdi32.CreateDIBSection(
                self.hdc_screen, ctypes.byref(bmi), DIB_RGB_COLORS,
                ctypes.byref(bits), None, 0,
            )
            if not hbmp:
                log("CreateDIBSection failed: %s" % ctypes.get_last_error())
                return
            dc = gdi32.CreateCompatibleDC(self.hdc_screen)
            old = gdi32.SelectObject(dc, hbmp)
            self._dib_size = (w, h)
            self._dib_bmp = hbmp
            self._dib_dc = dc
            self._dib_bits = bits
            self._dib_old = old

        if fresh or dirty is None:
            data = img.convert("RGBA").tobytes("raw", "BGRA")
            ctypes.memmove(self._dib_bits, data, len(data))
        else:
            stride = w * 4
            base = self._dib_bits.value
            for (x0, y0, x1, y1) in dirty:
                x0 = max(0, min(w, int(x0)))
                x1 = max(0, min(w, int(x1)))
                y0 = max(0, min(h, int(y0)))
                y1 = max(0, min(h, int(y1)))
                if x1 <= x0 or y1 <= y0:
                    continue
                sub = img.crop((x0, y0, x1, y1))
                data = sub.convert("RGBA").tobytes("raw", "BGRA")
                row = (x1 - x0) * 4
                # 注意：buf 必须在循环期间保持引用，否则地址会悬空
                buf = (ctypes.c_char * len(data)).from_buffer_copy(data)
                src = ctypes.addressof(buf)
                off = y0 * stride + x0 * 4
                for r in range(y1 - y0):
                    ctypes.memmove(base + off + r * stride,
                                   src + r * row, row)

        size = SIZE(w, h)
        dst = POINT(x, y)
        src = POINT(0, 0)
        a = max(0, min(255, int(alpha)))
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, a, AC_SRC_ALPHA)
        ok = user32.UpdateLayeredWindow(
            hwnd, self.hdc_screen, ctypes.byref(dst), ctypes.byref(size),
            self._dib_dc, ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA,
        )
        if not ok:
            log("UpdateLayeredWindow failed: %s" % ctypes.get_last_error())

    def _release_dib(self):
        if self._dib_dc:
            gdi32.SelectObject(self._dib_dc, self._dib_old)
            gdi32.DeleteDC(self._dib_dc)
        if self._dib_bmp:
            gdi32.DeleteObject(self._dib_bmp)
        self._dib_size = None
        self._dib_bmp = None
        self._dib_dc = None
        self._dib_bits = None
        self._dib_old = None

    # ------------------------------------------------------------ 提示条
    TOAST_MAX_Q = 4         # 排队上限：再多就丢最老的，别越积越多
    TOAST_FADE_IN = 0.18
    TOAST_FADE_OUT = 0.26

    def _toast_img(self, text, level=None):
        pal = self.pal
        f = _font(15)
        pad_x, pad_y = 18, 12
        tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        box = tmp.textbbox((0, 0), text, font=f)
        tw, th = box[2] - box[0], box[3] - box[1]
        dot = 18 if level else 0
        w, h = tw + pad_x * 2 + dot, th + pad_y * 2
        img = Image.new("RGB", (w, h), pal["chrome_bg"])
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([0, 0, w - 1, h - 1], radius=10,
                            fill=pal["chrome_bg"],
                            outline=pal["chrome_outline"], width=1)
        if level:
            # 绿=完整 / 黄=有缺口 / 红=失败，一眼看出这张图能不能用
            color = {"ok": (52, 211, 153), "warn": (251, 191, 36),
                     "fail": (248, 113, 113)}.get(level, (52, 211, 153))
            cy = h // 2
            d.ellipse([pad_x - 2, cy - 4, pad_x + 6, cy + 4], fill=color)
        d.text((pad_x + dot, pad_y - box[1]), text, font=f,
               fill=pal["chrome_text"])
        return img

    def _toast_work_area(self):
        """主显示器工作区 (x1, y1, x2, y2)：任务栏之外的可用区域。

        用 rcWork 而不是整屏矩形——否则提示条会压在任务栏上（任务栏在底部
        时正好被盖掉一半）。拿不到就退回整屏，至少不会崩。
        """
        try:
            sw = user32.GetSystemMetrics(SM_CXSCREEN)
            sh = user32.GetSystemMetrics(SM_CYSCREEN)
            hmon = user32.MonitorFromPoint(POINT(sw // 2, sh // 2),
                                           MONITOR_DEFAULTTONEAREST)
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcWork
                if (r.right - r.left) > 240 and (r.bottom - r.top) > 160:
                    return (int(r.left), int(r.top),
                            int(r.right), int(r.bottom))
        except Exception:
            pass
        try:
            return (0, 0, user32.GetSystemMetrics(SM_CXSCREEN),
                    user32.GetSystemMetrics(SM_CYSCREEN))
        except Exception:
            return (0, 0, 1920, 1080)

    def _toast_place(self, w, h):
        """提示条摆位：工作区右下角，避开任务栏。"""
        x1, y1, x2, y2 = self._toast_work_area()
        x = max(x1 + 8, x2 - w - 28)
        y = max(y1 + 8, y2 - h - 20)
        return x, y

    def show_toast(self, text, seconds=2.6, level=None):
        """提示条进队列：正在显示时排队，等它淡出后再弹下一条。

        以前是「新的直接顶掉旧的」，连续两条（比如保存完又报错）时前一条
        根本看不见。现在按顺序放，队列最多 TOAST_MAX_Q 条。
        """
        try:
            q = self._toast_q
            cur_txt = (self._toast_cur or {}).get("text")
            if (q and q[-1].get("text") == text) or (not q and cur_txt == text):
                return                      # 紧接着同一条不重复排
            if len(q) >= self.TOAST_MAX_Q:
                q.pop(0)                    # 队列满了丢最老的
            q.append(dict(text=text, seconds=float(seconds), level=level))
            if not self.toast_hwnd:
                self._toast_next()
        except Exception:
            log("toast error:\n" + traceback.format_exc())

    def _toast_next(self):
        """弹出队列里的下一条；队列空就什么都不做。"""
        q = self._toast_q
        if not q:
            self._toast_cur = None
            return
        item = q.pop(0)
        img = self._toast_img(item["text"], item["level"])
        w, h = img.size
        x, y = self._toast_place(w, h)
        hwnd = self._create_window(
            w, h, x, y,
            WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            None,
        )
        if not hwnd:
            self._toast_cur = None
            return
        self.toast_hwnd = hwnd
        self._toast_cur = dict(text=item["text"], img=img, x=x, y=y, w=w, h=h,
                               t0=time.time(), secs=item["seconds"],
                               alpha=-1, shown=False)
        self.toast_deadline = self._toast_cur["t0"] + item["seconds"]
        self._toast_apply(0)

    def _toast_apply(self, alpha):
        """按给定不透明度重画当前提示条（淡入淡出就靠它）。"""
        cur = self._toast_cur
        if not cur or not self.toast_hwnd:
            return
        a = max(0, min(255, int(alpha)))
        if a == cur.get("alpha"):
            return
        self._paint(self.toast_hwnd, cur["img"], cur["x"], cur["y"], alpha=a)
        cur["alpha"] = a
        if a > 0 and not cur.get("shown"):
            user32.ShowWindow(self.toast_hwnd, SW_SHOWNOACTIVATE)
            cur["shown"] = True
            self._keep_input_on_top()

    def _toast_tick(self):
        """主循环每轮调用：淡入 → 停留 → 淡出 → 弹下一条。"""
        cur = self._toast_cur
        if not cur:
            if self._toast_q and not self.toast_hwnd:
                self._toast_next()
            return
        if not self.toast_hwnd or not user32.IsWindow(self.toast_hwnd):
            # 窗口已经没了（比如被别处销毁）：直接接下一条
            self.toast_hwnd = None
            self._toast_cur = None
            self._toast_next()
            return
        now = time.time()
        el = now - cur["t0"]
        left = cur["secs"] - el
        if left <= 0:
            self._hide_toast()
            self._toast_next()
            return
        # 很短的提示条必须压缩淡入淡出：否则两段加起来比总时长还长，
        # 整条永远到不了满不透明，等于一直半透明地闪一下。
        fin = min(self.TOAST_FADE_IN, cur["secs"] * 0.3)
        fout = min(self.TOAST_FADE_OUT, cur["secs"] * 0.3)
        if el < fin:
            a = 255.0 * el / fin
        elif left < fout:
            a = 255.0 * left / fout
        else:
            a = 255.0
        self._toast_apply(a)

    def _hide_toast(self, clear_queue=False):
        if self.toast_hwnd:
            try:
                user32.DestroyWindow(self.toast_hwnd)
            except Exception:
                log("toast destroy error:\n" + traceback.format_exc())
            self.toast_hwnd = None
        self._toast_cur = None
        if clear_queue:
            self._toast_q = []

    def _refresh_theme(self):
        """重新解析主题：系统主题可能刚被用户改过，设置里也可能刚改过。"""
        self.theme = resolve_theme(self.cfg)
        self.pal = THEMES.get(self.theme, THEMES["dark"])

    # ------------------------------------------------------------ 截图流程
    def start_capture(self):
        if self.hwnd:
            return
        try:
            self._update_metrics()
            self._refresh_theme()
            # 先把提示条收掉，避免被拍进图里（排队的也一起清掉）
            self._hide_toast(clear_queue=True)
            time.sleep(0.06)

            self.full = ImageGrab.grab(all_screens=True).convert("RGB")
            if self.full.size != (self.vw, self.vh):
                log("size mismatch grab=%s virtual=%s" % (self.full.size, (self.vw, self.vh)))
            black = Image.new("RGB", self.full.size, (0, 0, 0))
            self.dark = Image.blend(self.full, black, self.pal["dim"])

            self.start_pt = None
            self.cur_pt = None
            self.dragging = False
            self.drag_mode = False
            self.press_pt = None
            self.action = None
            self.need_render = False
            self.hint_note = None
            self.hover = None
            self.hover_rect = None
            self.long_rect = None
            self.long_pending = None
            self.long_prefill = None
            self.long_edited = False
            # 框已画好、工具条在等点击：sel 是屏幕坐标 (x1,y1,x2,y2)，
            # sel_kind 区分「拖出来的框」和「单击选中的窗口」——前者框内
            # 一个像素都不裁，后者长截图时用系统矩形预填。
            self.sel = None
            self.sel_kind = ""
            self.tb_hover = None
            self._mag_key = None
            self.mouse_pt = None
            # 一进来就识别鼠标下的窗口，省掉先动一下鼠标
            try:
                pt = POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                self.mouse_pt = (pt.x - self.vx, pt.y - self.vy)
                self._update_hover(self.mouse_pt)
            except Exception:
                pass

            self.drag_kind = None
            self.drag_sel0 = None
            self.drag_start = None
            self._frame = None
            self._prev_rects = []
            self._ov_create()
            # 一进来就把悬停高亮和放大镜画出来，不必等鼠标先动一下
            self.need_render = True
        except Exception:
            log("start_capture error:\n" + traceback.format_exc())
            self._cleanup_capture()

    def _bbox(self):
        if not self.start_pt or not self.cur_pt:
            return None
        x1, y1 = self.start_pt
        x2, y2 = self.cur_pt
        x1, x2 = min(x1, x2), max(x1, x2)
        y1, y2 = min(y1, y2), max(y1, y2)
        x1 = max(0, min(x1, self.vw))
        x2 = max(0, min(x2, self.vw))
        y1 = max(0, min(y1, self.vh))
        y2 = max(0, min(y2, self.vh))
        return x1, y1, x2, y2

    # ------------------------------------------------------------ 绘制
    def _rect_rel(self, rect):
        """屏幕坐标 -> 截图位图坐标（考虑多显示器负坐标，并做边界裁剪）。"""
        x1, y1, x2, y2 = rect
        x1 = max(0, min(x1 - self.vx, self.vw))
        x2 = max(0, min(x2 - self.vx, self.vw))
        y1 = max(0, min(y1 - self.vy, self.vh))
        y2 = max(0, min(y2 - self.vy, self.vh))
        return x1, y1, x2, y2

    def _update_hover(self, pt):
        sx, sy = pt[0] + self.vx, pt[1] + self.vy
        try:
            hit = hit_test_window(sx, sy)
        except Exception:
            hit = None
        rect = hit[1] if hit else None
        if rect != self.hover_rect or (hit and self.hover and hit[0] != self.hover[0]):
            self.hover = hit
            self.hover_rect = rect
            self.need_render = True
            if hit:
                log("hover cls=%s rect=%s title=%s"
                    % (hit[3], hit[1], _safe_title(hit[2])))
            else:
                log("hover none")

    def _cached(self, key, builder):
        """文字类元素每帧重画很贵（字体栅格化），按内容缓存成位图。"""
        el = self._elem_cache.get(key)
        if el is None:
            if len(self._elem_cache) > 96:
                self._elem_cache.clear()
            el = builder()
            self._elem_cache[key] = el
        return el

    def _tag_img(self, text):
        def build():
            f = _font(13)
            probe = ImageDraw.Draw(Image.new("RGB", (4, 4)))
            tb = probe.textbbox((0, 0), text, font=f)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            el = Image.new("RGBA", (tw + 13, th + 9), ACCENT + (255,))
            ImageDraw.Draw(el).text((6, 4 - tb[1]), text, font=f,
                                    fill=(255, 255, 255))
            return el
        return self._cached(("tag", text), build)

    def _hint_img(self, text, accent=False):
        def build():
            pal = self.pal
            f = _font(14)
            probe = ImageDraw.Draw(Image.new("RGB", (4, 4)))
            tb = probe.textbbox((0, 0), text, font=f)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
            pad_x, pad_y = 16, 11
            bw, bh = tw + pad_x * 2, th + pad_y * 2
            bg = pal["btn_accent"] if accent else pal["chrome_bg"]
            el = Image.new("RGB", (bw + 1, bh + 1), bg)
            dd = ImageDraw.Draw(el)
            dd.rounded_rectangle([0, 0, bw, bh], radius=9, fill=bg)
            dd.text((pad_x, pad_y - tb[1]), text, font=f,
                    fill=(255, 255, 255) if accent else pal["chrome_text"])
            return el
        return self._cached(("hint", text, accent, self.theme), build)

    # ------------------------------------------------------------ 选区工具条
    def _toolbar_layout(self):
        """工具条的 (背景矩形, [(动作, 文案, 按钮矩形)])，都算在位图坐标里。

        优先贴在框的下方；下方放不下就翻到上方；实在没地方就贴屏幕边。
        工具条只在选区层里出现，开截之前选区层就销毁了，不会进画面。
        """
        items = [
            ("copy", T("tb_copy"), 56),
            ("save", T("tb_save"), 56),
        ]
        if self.long_enabled:
            items += [
                ("long_down", T("tb_long_down"), 88),
                ("long_up", T("tb_long_up"), 88),
            ]
        pad, gap, bh = 6, 4, 36
        tw = pad * 2 + sum(w for _k, _l, w in items) + gap * (len(items) - 1)
        th = bh + pad * 2
        r = self._rect_rel(self.sel)
        x = min(max(8, r[2] - tw), max(8, self.vw - tw - 8))
        y = r[3] + 8
        if y + th > self.vh - 8:
            y = r[1] - th - 8
        y = max(8, y)
        rects = []
        cx = x + pad
        for key, label, w in items:
            rects.append((key, label, (cx, y + pad, w, bh)))
            cx += w + gap
        return (x, y, tw, th), rects

    def _toolbar_hit(self, pt):
        if not self.sel:
            return None
        try:
            _box, rects = self._toolbar_layout()
        except Exception:
            return None
        for key, _label, (x, y, w, h) in rects:
            if x <= pt[0] < x + w and y <= pt[1] < y + h:
                return key
        return None

    def _toolbar_img(self, box, rects, hover):
        tw, th = box[2], box[3]

        def build():
            pal = self.pal
            el = Image.new("RGB", (tw, th), pal["chrome_bg"])
            dd = ImageDraw.Draw(el)
            dd.rounded_rectangle([0, 0, tw - 1, th - 1], radius=10,
                                 fill=pal["chrome_bg"],
                                 outline=pal["chrome_outline"], width=1)
            f = _font(13)
            for key, label, (bx, by, bw, bh) in rects:
                hot = (key == hover)
                if key in ("long_down", "long_up"):
                    fill = (pal["btn_accent_hover"] if hot
                            else pal["btn_accent"])
                    fg = (255, 255, 255)
                else:
                    fill = pal["btn_hover"] if hot else pal["btn_bg"]
                    fg = pal["chrome_text"]
                lx, ly = bx - box[0], by - box[1]
                dd.rounded_rectangle([lx, ly, lx + bw - 1, ly + bh - 1],
                                     radius=7, fill=fill)
                tb = dd.textbbox((0, 0), label, font=f)
                dd.text((lx + (bw - (tb[2] - tb[0])) // 2,
                         ly + (bh - (tb[3] - tb[1])) // 2 - tb[1]),
                        label, font=f, fill=fg)
            return el
        labels = tuple((k, l) for k, l, _ in rects)
        return self._cached(("tb", labels, hover, tw, th, self.theme), build)

    # ------------------------------------------------------------ 分层叠加层
    OV_M = 9            # 装饰窗相对选区的外扩（给手柄留位置）
    OV_HANDLE = 9       # 手柄边长

    def _ov_new_dc(self, w, h):
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(self.hdc_screen, ctypes.byref(bmi),
                                      DIB_RGB_COLORS, ctypes.byref(bits),
                                      None, 0)
        if not hbmp:
            return None
        dc = gdi32.CreateCompatibleDC(self.hdc_screen)
        old = gdi32.SelectObject(dc, hbmp)
        return dict(dc=dc, bmp=hbmp, bits=bits, old=old, size=(w, h))

    @staticmethod
    def _ov_free_dc(st):
        if not st or not st.get("dc"):
            return
        gdi32.SelectObject(st["dc"], st["old"])
        gdi32.DeleteDC(st["dc"])
        gdi32.DeleteObject(st["bmp"])
        st.update(dc=None, bmp=None, bits=None, old=None, size=None)

    def _ov_paint(self, name, img):
        """把 img 贴进某个装饰窗；尺寸变了就重建它的内存 DC。"""
        st = self._ov[name]
        if st["dc"] is None or st["size"] != img.size:
            self._ov_free_dc(st)
            new = self._ov_new_dc(img.size[0], img.size[1])
            if not new:
                return
            st.update(new)
        data = img.convert("RGBA").tobytes("raw", "BGRA")
        ctypes.memmove(st["bits"], data, len(data))
        hdc = user32.GetDC(st["hwnd"])
        w, h = st["size"]
        gdi32.BitBlt(hdc, 0, 0, w, h, st["dc"], 0, 0, SRCCOPY)
        user32.ReleaseDC(st["hwnd"], hdc)

    def _keep_input_on_top(self):
        """把输入窗抬回 Z 序顶部。**任何** SnipTool 窗口显示之后都要调。

        根因（渲染层改动引入的回归）：`ShowWindow(SW_SHOWNA / SW_SHOWNOACTIVATE)`
        会把窗口提到 Z 序顶部。图层靠 `WM_NCHITTEST → HTTRANSPARENT` 穿透，但
        系统路由是「从 Z 序顶层往下找第一个非透明窗口」——图层一旦压到输入窗
        上面，就会抢走全部鼠标消息。

        表现：遮罩出来了、键盘能用（空格能出长截图框）、鼠标拖动完全没反应。
        真机实测：4 个 SnipToolLayer 压在输入窗之上，`WindowFromPoint` 每次都
        停在图层上，而输入窗自己的 NCHITTEST 明明返回 HTCLIENT。
        """
        if not self.hwnd:
            return
        try:
            user32.SetWindowPos(self.hwnd, wintypes.HWND(HWND_TOPMOST),
                                0, 0, 0, 0,
                                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        except Exception:
            pass

    def _ov_place(self, name, x, y, w, h, show=True):
        """摆放装饰窗。位置没变就什么都不做——SetWindowPos 会触发 DWM 合成，
        每帧对四个窗各调一次是白花的开销。"""
        st = self._ov[name]
        if not show:
            if st["visible"]:
                user32.ShowWindow(st["hwnd"], SW_HIDE)
                st["visible"] = False
                st["pos"] = None
            return
        pos = (int(x), int(y), int(w), int(h))
        if st.get("pos") != pos:
            user32.SetWindowPos(st["hwnd"], None, pos[0], pos[1], pos[2],
                                pos[3], SWP_NOZORDER | SWP_NOACTIVATE)
            st["pos"] = pos
        if not st["visible"]:
            user32.ShowWindow(st["hwnd"], SW_SHOWNA)
            st["visible"] = True
            self._keep_input_on_top()

    @staticmethod
    def _ov_round_rgn(w, h, r):
        return gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, r * 2, r * 2)

    def _ov_handle_points(self, w, h):
        M = self.OV_M
        xs = [M, M + w // 2, M + w]
        ys = [M, M + h // 2, M + h]
        pts = []
        for i, x in enumerate(xs):
            for j, y in enumerate(ys):
                if i == 1 and j == 1:
                    continue          # 正中间不是手柄
                pts.append((x, y))
        return pts

    def _ov_tag_draw(self, text):
        """尺寸标签用 GDI 画：返回 (宽, 高, 绘制回调)。"""
        sz = wintypes.SIZE(0, 0)
        try:
            gdi32.GetTextExtentPoint32W(self.hdc_screen, text, len(text),
                                        ctypes.byref(sz))
        except Exception:
            pass
        tw = max(24, sz.cx + 13)
        th = 22
        accent = ACCENT[0] | (ACCENT[1] << 8) | (ACCENT[2] << 16)
        font = getattr(self, "hfont", None)

        def draw(hdc):
            b = gdi32.CreateSolidBrush(accent)
            rc = wintypes.RECT(0, 0, tw, th)
            user32.FillRect(hdc, ctypes.byref(rc), b)
            gdi32.DeleteObject(b)
            old = None
            if font:
                old = gdi32.SelectObject(hdc, font)
            gdi32.SetBkMode(hdc, TRANSPARENT_BK)
            gdi32.SetTextColor(hdc, 0x00FFFFFF)
            rct = wintypes.RECT(6, 0, tw - 6, th)
            user32.DrawTextW(hdc, text, -1, ctypes.byref(rct),
                             DT_LEFT | DT_VCENTER | DT_SINGLELINE)
            if old:
                gdi32.SelectObject(hdc, old)
        return tw, th, draw

    def _ov_chrome_draw(self, w, h, handles):
        """返回 GDI 绘制回调：红框环 + 8 个手柄。零位图分配。"""
        M = self.OV_M
        half = self.OV_HANDLE // 2
        pts = self._ov_handle_points(w, h) if handles else []
        ring = [(M - 2, M - 2, w + 4, 2), (M - 2, M + h, w + 4, 2),
                (M - 2, M, 2, h), (M + w, M, 2, h)]
        accent = ACCENT[0] | (ACCENT[1] << 8) | (ACCENT[2] << 16)
        white = 0x00FFFFFF
        dark = 40 | (40 << 8) | (46 << 16)

        def draw(hdc):
            b = gdi32.CreateSolidBrush(accent)
            for (x, y, rw, rh) in ring:
                rc = wintypes.RECT(x, y, x + rw, y + rh)
                user32.FillRect(hdc, ctypes.byref(rc), b)
            gdi32.DeleteObject(b)
            if not pts:
                return
            bd = gdi32.CreateSolidBrush(dark)
            bw = gdi32.CreateSolidBrush(white)
            for (hx, hy) in pts:
                rc = wintypes.RECT(hx - half - 1, hy - half - 1,
                                   hx + half + 2, hy + half + 2)
                user32.FillRect(hdc, ctypes.byref(rc), bd)
                rc2 = wintypes.RECT(hx - half, hy - half,
                                    hx + half + 1, hy + half + 1)
                user32.FillRect(hdc, ctypes.byref(rc2), bw)
            gdi32.DeleteObject(bd)
            gdi32.DeleteObject(bw)
        return draw

    def _ov_chrome_rgn(self, w, h, handles):
        """装饰窗区域 = 红框环（外框减内框）∪ 8 个手柄。区域交给系统接管。"""
        M = self.OV_M
        outer = gdi32.CreateRectRgn(0, 0, w + 2 * M, h + 2 * M)
        inner = gdi32.CreateRectRgn(M, M, M + w, M + h)
        ring = gdi32.CreateRectRgn(0, 0, 0, 0)
        gdi32.CombineRgn(ring, outer, inner, RGN_DIFF)
        gdi32.DeleteObject(outer)
        gdi32.DeleteObject(inner)
        if not handles:
            return ring
        half = self.OV_HANDLE // 2
        acc = ring
        for (hx, hy) in self._ov_handle_points(w, h):
            r = gdi32.CreateRectRgn(hx - half, hy - half,
                                    hx + half + 1, hy + half + 1)
            new = gdi32.CreateRectRgn(0, 0, 0, 0)
            gdi32.CombineRgn(new, acc, r, RGN_OR)
            gdi32.DeleteObject(r)
            if acc is not ring:
                gdi32.DeleteObject(acc)
            acc = new
        if acc is not ring:
            gdi32.DeleteObject(ring)
        return acc

    LAYER_CLS = "SnipToolLayer"

    def _register_layer_class(self):
        """图层窗口专用类：hbrBackground = NULL，DefWindowProc 不处理 WM_PAINT。

        用系统 STATIC 类会被它在重绘时擦掉背景——我们 BitBlt 上去的压暗层、
        工具条内容会被抹掉。这是不擦背景的专用类存在的唯一理由。
        """
        if getattr(self, "_layer_cls_ok", False):
            return True
        wc = WNDCLASSEX()
        wc.cbSize = ctypes.sizeof(WNDCLASSEX)
        wc.style = 0
        wc.lpfnWndProc = _LAYER_WNDPROC
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.hbrBackground = None
        wc.lpszClassName = self.LAYER_CLS
        if not user32.RegisterClassExW(ctypes.byref(wc)):
            err = ctypes.get_last_error()
            if err != 1410:          # 1410 = 类已注册
                log("RegisterClassEx failed for layer: %s" % err)
                return False
        self._layer_cls_ok = True
        return True

    def _ov_create(self):
        """建好全部叠加层窗口。输入窗沿用 self.hwnd（WndProc/光标/焦点不变）。"""
        self._ov_destroy()
        if not self._register_layer_class():
            return None
        ov = {}

        def mk(name, show=True):
            # 鼠标穿透靠 _layer_wndproc 里的 WM_NCHITTEST -> HTTRANSPARENT，
            # 不是靠 WS_EX_TRANSPARENT（那个只管绘制顺序，不管命中测试）。
            # 加上 NOACTIVATE 是为了不抢焦点。输入窗（self.hwnd）不带这些——
            # 鼠标键盘必须由它接收。
            hwnd = user32.CreateWindowExW(
                WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT
                | WS_EX_NOACTIVATE, self.LAYER_CLS, "",
                WS_POPUP | (WS_VISIBLE if show else 0),
                self.vx, self.vy, self.vw, self.vh, None, None,
                kernel32.GetModuleHandleW(None), None)
            ov[name] = dict(hwnd=hwnd, dc=None, bmp=None, bits=None, old=None,
                            size=None, key=None, visible=bool(show))
            return hwnd

        mk("bright")
        mk("dim")
        for name in ("chrome", "tag", "mag", "tb", "hint"):
            mk(name, show=False)
        self._ov = ov          # 先挂上，后面 _ov_paint 要用
        _OWN_HWNDS.clear()
        _LAYER_STATE.clear()
        for st in ov.values():
            if st["hwnd"]:
                _OWN_HWNDS.add(st["hwnd"])
                _LAYER_STATE[st["hwnd"]] = st
        # 两个整屏层各画一次，之后不再碰
        self._ov_paint("bright", self.full)
        self._ov_paint("dim", self.dark)
        # 输入窗：全屏透明，只收鼠标键盘
        hwnd = self._create_window(
            self.vw, self.vh, self.vx, self.vy,
            WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW,
            self.hcursor, title=self.WND_OVERLAY)
        if not hwnd:
            self._ov_destroy()
            return None
        user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
        self.hwnd = hwnd
        _OWN_HWNDS.add(hwnd)
        # 明确层叠顺序：bright < dim < 装饰 < 放大镜 < 工具条/提示条 < 输入
        # 放大镜压在红框之上，但工具条和提示条要永远看得见（它们是操作入口）。
        order = ["bright", "dim", "chrome", "tag", "mag", "tb", "hint"]
        for name in order:
            st = ov[name]
            if st["hwnd"]:
                user32.SetWindowPos(st["hwnd"], wintypes.HWND(HWND_TOPMOST),
                                    self.vx, self.vy, self.vw, self.vh,
                                    SWP_NOACTIVATE)
        user32.ShowWindow(hwnd, SW_SHOW)
        user32.SetForegroundWindow(hwnd)
        user32.SetFocus(hwnd)
        user32.SetWindowPos(hwnd, wintypes.HWND(HWND_TOPMOST), self.vx, self.vy,
                            self.vw, self.vh, 0x0040)
        return hwnd

    def _ov_destroy(self):
        """销毁全部图层窗口。

        必须「无论发生什么都执行完」：任何一个窗口失败都不能影响其他窗口，
        否则整屏不透明层会留在桌面上把电脑锁死。所以逐个 try/except，
        并且用 _OWN_HWNDS 兜底——即使 self._ov 丢了也要按登记过的句柄清。
        """
        ov = getattr(self, "_ov", None) or {}
        self._ov = {}
        input_hwnd = getattr(self, "hwnd", None)
        hwnds = []
        for st in ov.values():
            h = st.get("hwnd")
            if h and h not in hwnds:
                hwnds.append(h)
        for h in list(_OWN_HWNDS):
            # 输入窗由 cancel_capture / 主循环管，这里绝不能顺手销毁
            if h not in hwnds and h != input_hwnd:
                hwnds.append(h)
        _OWN_HWNDS.clear()
        _LAYER_STATE.clear()

        for st in ov.values():
            try:
                self._ov_free_dc(st)
            except Exception:
                log("ov free dc error:\n" + traceback.format_exc())
        for h in hwnds:
            try:
                if user32.IsWindow(h):
                    # 先隐藏再销毁：万一 DestroyWindow 在某个窗口上卡住，
                    # 至少它已经不再挡住鼠标
                    user32.ShowWindow(h, SW_HIDE)
                    user32.DestroyWindow(h)
            except Exception:
                log("ov destroy error hwnd=%s:\n%s"
                    % (h, traceback.format_exc()))
        return len(hwnds)

    def _hint_state(self):
        """当前该显示哪条提示（文案, 是否强调）。"""
        if self.hint_note and time.time() < self.hint_note_until:
            return self.hint_note, True
        if self.dragging and self.drag_mode:
            return T("hint_drag"), False
        if self.long_rect:
            key = "hint_long_box"
            if self.long_edited:
                key = "hint_long_box_i"
                cr = (self._client_rect(self.hover[0])
                      if self.hover and self.hover[0] else None)
                if cr:
                    bx, by, bw2, bh2 = self.long_rect
                    if (abs(by - cr[1]) <= 3
                            or abs(by + bh2 - (cr[1] + cr[3])) <= 3):
                        key = "hint_long_box_edge"
            return T(key), True
        if self.hover_rect:
            return T("hint_window"), False
        return T("hint_free"), False

    def _ov_hole(self):
        """当前该亮起来的矩形（屏幕坐标），没有就返回 None。"""
        if self.dragging and self.drag_mode and not self.drag_kind:
            b = self._bbox()
            if b and b[2] > b[0] and b[3] > b[1]:
                return (b[0] + self.vx, b[1] + self.vy,
                        b[2] + self.vx, b[3] + self.vy)
        if self.sel:
            return tuple(self.sel)
        if self.long_rect:
            x, y, w, h = self.long_rect
            return (x, y, x + w, y + h)
        if self.hover_rect:
            return tuple(self.hover_rect)
        return None

    # ------------------------------------------------------------ 放大镜
    MAG_Z = 8            # 放大倍数
    MAG_SW = 21          # 取样区域宽（源像素）
    MAG_SH = 15          # 取样区域高（源像素）
    MAG_FOOT = 22        # 底部读数条高度

    def _mag_want(self):
        """放大镜此刻该不该出现。

        只在「正在挑范围」的时候出现：框已经定好、工具条在等点击时收起来，
        免得挡住按钮；长截图框阶段同理。
        """
        if not getattr(self, "magnifier", True) or not self.full:
            return False
        if self.long_rect:
            return False
        if self.sel and not self.dragging:
            return False
        return True

    def _mag_img(self, px, py):
        """px/py 是屏幕坐标。返回放大镜位图（RGB）。

        取样窗口越界时用黑边补齐——否则贴边选区时放大镜会缺一块，看着像 bug。
        """
        Z, SW, SH = self.MAG_Z, self.MAG_SW, self.MAG_SH
        fw, fh = self.full.size
        cx, cy = int(px - self.vx), int(py - self.vy)
        x0, y0 = cx - SW // 2, cy - SH // 2
        src = Image.new("RGB", (SW, SH), (0, 0, 0))
        sx0, sy0 = max(0, x0), max(0, y0)
        sx1, sy1 = min(fw, x0 + SW), min(fh, y0 + SH)
        if sx1 > sx0 and sy1 > sy0:
            src.paste(self.full.crop((sx0, sy0, sx1, sy1)), (sx0 - x0, sy0 - y0))
        zoom = src.resize((SW * Z, SH * Z), Image.NEAREST)
        bw, foot = 2, self.MAG_FOOT
        W, H = SW * Z + bw * 2, SH * Z + bw * 2 + foot
        pal = self.pal
        img = Image.new("RGB", (W, H), pal["chrome_bg"])
        img.paste(zoom, (bw, bw))
        d = ImageDraw.Draw(img)
        # 像素网格：**只在相邻像素颜色不同处**画线。
        # 原来每格都画满，在纯色背景（白底文档、聊天窗口）上就是一片灰格子，
        # 反而把要看的内容盖住了。真正的用途是「数边」—— 只有颜色有变化
        # 的地方才需要数，纯色区域不需要任何线。
        src_px = src.load()
        for i in range(1, SW):
            for j in range(SH):
                if src_px[i - 1, j] != src_px[i, j]:
                    d.line([bw + i * Z, bw + j * Z,
                            bw + i * Z, bw + j * Z + Z - 1],
                           fill=(64, 64, 70))
        for j in range(1, SH):
            for i in range(SW):
                if src_px[i, j - 1] != src_px[i, j]:
                    d.line([bw + i * Z, bw + j * Z,
                            bw + i * Z + Z - 1, bw + j * Z],
                           fill=(64, 64, 70))
        # 准星：十字线 + 中心格描红
        ccx, ccy = bw + (SW // 2) * Z, bw + (SH // 2) * Z
        d.line([bw, ccy + Z // 2, W - bw, ccy + Z // 2], fill=ACCENT)
        d.line([ccx + Z // 2, bw, ccx + Z // 2, bw + SH * Z], fill=ACCENT)
        d.rectangle([ccx, ccy, ccx + Z - 1, ccy + Z - 1], outline=ACCENT)
        # 读数：屏幕坐标 + 色值
        try:
            r, g, b = self.full.getpixel(
                (max(0, min(fw - 1, cx)), max(0, min(fh - 1, cy))))
        except Exception:
            r = g = b = 0
        text = "%d, %d  #%02X%02X%02X" % (int(px), int(py), r, g, b)
        f = _font(12)
        tb = d.textbbox((0, 0), text, font=f)
        tx = max(4, (W - (tb[2] - tb[0])) // 2)
        ty = bw + SH * Z + (foot - (tb[3] - tb[1])) // 2 - tb[1]
        d.text((tx, ty), text, font=f, fill=pal["chrome_text"])
        return img

    def _mag_place(self, px, py, w, h):
        """放大镜贴边自动翻转：默认在光标右下，放不下就换到左边/上边。

        永远不盖住光标本身——放大镜是给「看清光标周围」的，盖住就本末倒置了。
        """
        off = 22
        x = px + off
        y = py + off
        if x + w > self.vx + self.vw - 4:
            x = px - off - w
        if y + h > self.vy + self.vh - 4:
            y = py - off - h
        x = max(self.vx + 4, min(int(x), self.vx + self.vw - w - 4))
        y = max(self.vy + 4, min(int(y), self.vy + self.vh - h - 4))
        return x, y

    def _ov_layout(self):
        """每帧：压暗层挖洞 + 摆放装饰窗。零像素运算。

        注意「从隐藏变为显示」时必须重画：窗口被隐藏再显示时，系统可能已经
        丢掉它的内容，而缓存键没变就会跳过重绘，结果是空白窗口。
        """
        ov = self._ov
        if not ov or not ov.get("dim", {}).get("hwnd"):
            return
        hole = self._ov_hole()

        # 1) 压暗层挖洞
        rgn = gdi32.CreateRectRgn(0, 0, self.vw, self.vh)
        if hole:
            inner = gdi32.CreateRectRgn(
                int(hole[0] - self.vx), int(hole[1] - self.vy),
                int(hole[2] - self.vx), int(hole[3] - self.vy))
            gdi32.CombineRgn(rgn, rgn, inner, RGN_DIFF)
            gdi32.DeleteObject(inner)
        user32.SetWindowRgn(ov["dim"]["hwnd"], rgn, True)

        # 2) 红框 + 手柄
        if hole:
            x1, y1, x2, y2 = [int(v) for v in hole]
            w, h = max(1, x2 - x1), max(1, y2 - y1)
            handles = bool(self.sel)
            st = ov["chrome"]
            key = (w, h, handles)
            M = self.OV_M
            self._ov_place("chrome", x1 - M, y1 - M, w + 2 * M, h + 2 * M)
            if st["key"] != key or not st["visible"]:
                # 内容用 GDI 现画（不分配位图），这里只更新绘制回调与区域
                self._ov_free_dc(st)
                st["size"] = (w + 2 * M, h + 2 * M)
                st["draw"] = self._ov_chrome_draw(w, h, handles)
                user32.SetWindowRgn(st["hwnd"],
                                    self._ov_chrome_rgn(w, h, handles), True)
                st["key"] = key
                user32.InvalidateRect(st["hwnd"], None, True)
        else:
            self._ov_place("chrome", 0, 0, 1, 1, show=False)

        # 3) 尺寸标签（拖框时数字每帧都变，用 GDI 现画，不生成位图）
        if hole:
            w, h = int(hole[2] - hole[0]), int(hole[3] - hole[1])
            label = "%d × %d" % (w, h)
            if self.long_rect:
                label += "  长截图"
            st = ov["tag"]
            if st["key"] != label or not st["visible"]:
                self._ov_free_dc(st)
                tw, th, draw = self._ov_tag_draw(label)
                st["size"] = (tw, th)
                st["draw"] = draw
                st["key"] = label
                user32.InvalidateRect(st["hwnd"], None, True)
            tw, th = st["size"]
            tx, ty = int(hole[0]), int(hole[1]) - th - 4
            if ty < self.vy + 2:
                tx, ty = int(hole[0]) + 6, int(hole[1]) + 6
            self._ov_place("tag", tx, ty, tw, th)
        else:
            self._ov_place("tag", 0, 0, 1, 1, show=False)

        # 4) 工具条（只在选区已定时出现）
        if self.sel:
            box, rects = self._toolbar_layout()
            st = ov["tb"]
            key = (tuple((k, l) for k, l, _ in rects), self.tb_hover)
            need = st["key"] != key or not st["visible"]
            self._ov_place("tb", box[0] + self.vx, box[1] + self.vy,
                           box[2], box[3])
            if need:
                self._ov_paint("tb", self._toolbar_img(box, rects, self.tb_hover))
                user32.SetWindowRgn(st["hwnd"],
                                    self._ov_round_rgn(box[2], box[3], 10), True)
                st["key"] = key
        else:
            self._ov_place("tb", 0, 0, 1, 1, show=False)

        # 5) 提示条
        text, accent = self._hint_state()
        if text:
            st = ov["hint"]
            key = (text, accent)
            need = st["key"] != key or not st["visible"]
            if need:
                self._ov_paint("hint", self._hint_img(text, accent))
                bw, bh = st["size"]
                user32.SetWindowRgn(st["hwnd"],
                                    self._ov_round_rgn(bw, bh, 9), True)
                st["key"] = key
            bw, bh = st["size"]
            bx = max(8, (self.vw - bw) // 2)
            by = max(8, self.vh - bh - 72)
            self._ov_place("hint", bx + self.vx, by + self.vy, bw, bh)
        else:
            self._ov_place("hint", 0, 0, 1, 1, show=False)

        # 6) 放大镜（只在挑范围/拖框时出现；内容跟着光标走）
        st = ov.get("mag")
        if st and st.get("hwnd"):
            mp = self.mouse_pt
            if self._mag_want() and mp:
                px, py = int(mp[0] + self.vx), int(mp[1] + self.vy)
                key = (px, py)
                if st.get("key") != key or not st["visible"] \
                        or not st.get("size"):
                    self._ov_paint("mag", self._mag_img(px, py))
                    st["key"] = key
                if st.get("size"):
                    mw, mh = st["size"]
                    mx, my = self._mag_place(px, py, mw, mh)
                    self._ov_place("mag", mx, my, mw, mh)
                else:
                    self._ov_place("mag", 0, 0, 1, 1, show=False)
            else:
                self._ov_place("mag", 0, 0, 1, 1, show=False)

    # ------------------------------------------------------------ 选区手柄
    def _handle_hit(self, pt):
        """选区已定时：命中手柄返回 ('resize', 方位)，命中框内返回 ('move', None)。"""
        if not self.sel:
            return None
        x1, y1, x2, y2 = self.sel
        lx, ly = pt[0] + self.vx, pt[1] + self.vy
        half = self.OV_HANDLE // 2 + 3
        w, h = x2 - x1, y2 - y1
        pts = [("nw", x1, y1), ("n", x1 + w // 2, y1), ("ne", x2, y1),
               ("w", x1, y1 + h // 2), ("e", x2, y1 + h // 2),
               ("sw", x1, y2), ("s", x1 + w // 2, y2), ("se", x2, y2)]
        for name, hx, hy in pts:
            if abs(lx - hx) <= half and abs(ly - hy) <= half:
                return ("resize", name)
        if x1 < lx < x2 and y1 < ly < y2:
            return ("move", None)
        return None

    def _drag_sel(self, pt):
        """拖动/拉伸选区。"""
        if not self.drag_kind or not self.drag_sel0:
            return
        lx, ly = pt[0] + self.vx, pt[1] + self.vy
        sx, sy = self.drag_start[0] + self.vx, self.drag_start[1] + self.vy
        dx, dy = lx - sx, ly - sy
        x1, y1, x2, y2 = self.drag_sel0
        kind, name = self.drag_kind
        if kind == "move":
            w, h = x2 - x1, y2 - y1
            nx1 = min(max(self.vx, x1 + dx), self.vx + self.vw - w)
            ny1 = min(max(self.vy, y1 + dy), self.vy + self.vh - h)
            self.sel = (nx1, ny1, nx1 + w, ny1 + h)
            return
        nx1, ny1, nx2, ny2 = x1, y1, x2, y2
        if "w" in name:
            nx1 = min(lx, x2 - 16)
        if "e" in name:
            nx2 = max(lx, x1 + 16)
        if "n" in name:
            ny1 = min(ly, y2 - 16)
        if "s" in name:
            ny2 = max(ly, y1 + 16)
        nx1 = max(self.vx, nx1)
        ny1 = max(self.vy, ny1)
        nx2 = min(self.vx + self.vw, nx2)
        ny2 = min(self.vy + self.vh, ny2)
        self.sel = (nx1, ny1, nx2, ny2)

    def _nudge_sel(self, vk, step=1, whole=False):
        """方向键微调选区。返回是否真的调了。

        默认移动「离光标最近的那条边」——你把鼠标停在哪个角，就是想调那个角。
        whole=True（Ctrl）时整体平移。step 由 Shift 决定：1 或 10。

        最小边长 16px，且四条边都不会被推出虚拟屏幕。
        """
        if not self.sel:
            return False
        dx = dy = 0
        if vk == VK_LEFT:
            dx = -step
        elif vk == VK_RIGHT:
            dx = step
        elif vk == VK_UP:
            dy = -step
        elif vk == VK_DOWN:
            dy = step
        else:
            return False
        step = max(1, int(step))
        x1, y1, x2, y2 = [int(v) for v in self.sel]
        vx, vy = self.vx, self.vy
        vx2, vy2 = vx + self.vw, vy + self.vh
        MIN = 16
        if whole:
            w, h = x2 - x1, y2 - y1
            nx1 = min(max(vx, x1 + dx), max(vx, vx2 - w))
            ny1 = min(max(vy, y1 + dy), max(vy, vy2 - h))
            self.sel = (nx1, ny1, nx1 + w, ny1 + h)
            self.need_render = True
            return True
        mp = self.mouse_pt
        mx = (mp[0] + vx) if mp else (x1 + x2) // 2
        my = (mp[1] + vy) if mp else (y1 + y2) // 2
        if dx:
            # 只在同轴的两条边里挑：按左右就调左右边，不去动上下
            if abs(mx - x1) <= abs(mx - x2):
                nx1 = min(max(vx, x1 + dx), x2 - MIN)
                self.sel = (nx1, y1, x2, y2)
            else:
                nx2 = max(min(vx2, x2 + dx), x1 + MIN)
                self.sel = (x1, y1, nx2, y2)
        else:
            if abs(my - y1) <= abs(my - y2):
                ny1 = min(max(vy, y1 + dy), y2 - MIN)
                self.sel = (x1, ny1, x2, y2)
            else:
                ny2 = max(min(vy2, y2 + dy), y1 + MIN)
                self.sel = (x1, y1, x2, ny2)
        self.need_render = True
        return True

    def render(self):
        """选区界面的每帧刷新：只改窗口区域和装饰窗位置，不重画像素。"""
        if not self.full:
            return
        try:
            self._ov_layout()
        except Exception:
            # 渲染出错绝不能把主循环带崩——主循环一死，图层就没人收了
            log("render error:\n" + traceback.format_exc())
            self.need_render = False

    def _save_image(self, img, note="", clipboard=True, save_file=True,
                    level=None, long=False):
        try:
            path = ""
            if save_file:
                os.makedirs(self.save_dir, exist_ok=True)
                path = os.path.join(
                    self.save_dir, time.strftime("shot_%Y%m%d_%H%M%S") + ".png")
                img.save(path, "PNG")
            ok = False
            if clipboard:
                ok = copy_image_to_clipboard(img)
            size_txt = "%d × %d" % img.size
            if save_file:
                log("saved %s clipboard=%s note=%s" % (_safe_path(path), ok, note))
            else:
                log("copied size=%s ok=%s note=%s" % (size_txt, ok, note))
            if long:
                text = T("toast_long_saved", size=size_txt)
            elif clipboard and save_file:
                text = (T("toast_copied", size=size_txt) if ok
                        else T("toast_saved_only", size=size_txt))
            elif clipboard:
                text = (T("toast_copied", size=size_txt) if ok
                        else T("toast_clip_fail", size=size_txt))
            else:
                text = T("toast_file_only", size=size_txt)
            self.show_toast(text + note, 2.2 if not note else 3.2, level=level)
        except Exception:
            log("save error:\n" + traceback.format_exc())

    def _finish_capture(self):
        bbox = self._bbox()
        if not bbox or (bbox[2] - bbox[0]) < 4 or (bbox[3] - bbox[1]) < 4:
            return
        self._save_image(self.full.crop(bbox))

    def _finish_window(self):
        """单击未拖动：截鼠标下那个窗口的完整外框。"""
        if not self.hover_rect or not self.full:
            log("finish_window skipped, rect=%s full=%s"
                % (self.hover_rect, bool(self.full)))
            return
        r = self._rect_rel(self.hover_rect)
        if (r[2] - r[0]) < 8 or (r[3] - r[1]) < 8:
            return
        log("finish_window rect=%s -> %s" % (self.hover_rect, r))
        self._save_image(self.full.crop(r))

    def _cleanup_capture(self):
        try:
            self._cleanup_capture_inner()
        except Exception:
            log("_cleanup_capture error:\n" + traceback.format_exc())
        finally:
            try:
                self._ov_destroy()
            except Exception:
                log("ov destroy in finally error:\n"
                    + traceback.format_exc())

    def _cleanup_capture_inner(self):
        self.hwnd = None
        self.full = None
        self.dark = None
        self.start_pt = None
        self.cur_pt = None
        self.dragging = False
        self.drag_mode = False
        self.press_pt = None
        self.need_render = False
        self.hover = None
        self.hover_rect = None
        self.hint_note = None
        self.long_rect = None
        self.long_pending = None
        self.long_prefill = None
        self.long_edited = False
        self.sel = None
        self.sel_kind = ""
        self.tb_hover = None
        self.drag_kind = None
        self.drag_sel0 = None
        self.drag_start = None

    def cancel_capture(self):
        self.action = "cancel"
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)

    def _on_window_closed(self):
        """截图窗口关掉后的收尾。

        图层销毁放在 finally 里：保存图片 / 写剪贴板 / 弹 toast 任何一步抛
        异常，都不能把整屏图层留在桌面上。
        """
        try:
            self._on_window_closed_inner()
        except Exception:
            log("_on_window_closed error:\n" + traceback.format_exc())
        finally:
            try:
                self._ov_destroy()
            except Exception:
                log("ov destroy in finally error:\n"
                    + traceback.format_exc())

    def _on_window_closed_inner(self):
        act = self.action
        self.action = None
        self.hwnd = None
        if act == "finish":
            self._finish_capture()
        elif act == "window":
            self._finish_window()
        elif act == "copy_sel":
            img = self._sel_image()
            if img is not None:
                self._save_image(img, clipboard=True, save_file=False)
        elif act == "save_sel":
            img = self._sel_image()
            if img is not None:
                self._save_image(img, clipboard=False, save_file=True)
        # act == "long"：self.long_job 已就位，由主循环在 WndProc 栈外执行
        self.full = None
        self.dark = None
        self.start_pt = None
        self.cur_pt = None
        self.dragging = False
        self.drag_mode = False
        self.press_pt = None
        self.need_render = False
        self.hover = None
        self.hover_rect = None
        self.hint_note = None
        self.sel = None
        self.sel_kind = ""
        self.tb_hover = None
        self.drag_kind = None
        self.drag_sel0 = None
        self.drag_start = None

    def _sel_image(self):
        if not self.sel or not self.full:
            return None
        r = self._rect_rel(self.sel)
        if (r[2] - r[0]) < 4 or (r[3] - r[1]) < 4:
            return None
        return self.full.crop(r)

    def _on_toolbar(self, key):
        """选区工具条的点击入口。"""
        if key == "copy":
            self.action = "copy_sel"
        elif key == "save":
            self.action = "save_sel"
        elif key in ("long_down", "long_up"):
            self._start_long_from_sel(1 if key == "long_down" else -1)
            return
        else:
            return
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)

    def _flash_hint(self, text, sec=2.4):
        """在选区层上闪一条提示，不弹窗、不打断操作。"""
        self.hint_note = text
        self.hint_note_until = time.time() + sec
        self.need_render = True

    def _start_long_from_sel(self, direction):
        """按当前选区直接开长截图：工具条点 ↓/↑，或键盘 空格/↑。"""
        if not self.long_enabled:
            self._flash_hint(T("hint_long_off"))
            return
        if not self.sel or not self.full:
            return
        sx1, sy1, sx2, sy2 = self.sel
        base = self._clip_rect((sx1, sy1, sx2 - sx1, sy2 - sy1))
        if not base:
            return
        # 注意：不能用 WindowFromPoint 找目标——选区层本身是全屏置顶窗口，
        # 会先命中它（然后被「全屏窗口不注入」的保护挡掉）。这里用拖动前
        # 悬停到的真实窗口；框画在哪个窗口上，就滚哪个窗口。
        root = self.hover[0] if self.hover else None
        target, trect, kind = find_scroll_target(base, root)
        if not target:
            self.hint_note = T("toast_long_unsupported")
            self.hint_note_until = time.time() + 3.0
            self.need_render = True
            log("long unsupported from toolbar, sel=%s" % (self.sel_kind,))
            return
        if self.sel_kind == "window":
            # 单击选中的是整个窗口：长截图改用系统矩形预填（Chromium 渲染
            # 子窗口 / 客户区 / 可滚动控件），天然避开标签栏、地址栏、状态栏。
            rect = trect
            if kind == "wheel":
                rw = user32.GetAncestor(target, 2) or target
                rect = self._render_rect(rw) or self._client_rect(rw) or trect
            rect = self._clip_rect(rect) or base
            rect = self._snap_box(rect)
            exact = False
            log("long from window sel=%s prefill=%s" % (base, rect))
        else:
            # 手画的框就是最终框，一个像素都不裁
            rect = base
            exact = True
        anchor = None
        if self.press_pt:
            anchor = (self.press_pt[0] + self.vx, self.press_pt[1] + self.vy)
        title = self.hover[2] if self.hover else ""
        self.long_job = (rect, target, trect, title, kind, exact, anchor,
                         direction)
        self.action = "long"
        log("long pick rect=%s exact=%s dir=%s sel=%s"
            % (rect, exact, direction, self.sel_kind))
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)

    # ------------------------------------------------------------ 滚动长截图
    def _build_long_frame(self, w, h, text, side="top", progress=None,
                          hover=False):
        """画提示框：外圈一行状态条 + 红框，中间完全透明。

        返回 (图, 截图区在图里的纵向起点, 取消按钮在图里的矩形)。
        状态条放在截图区**外面**：上方没地方就放下面。绝不通过缩小截图区来
        腾位置——那会直接吃掉画面顶部，而且状态条文字每帧都在变，正是固定栏
        被逐段贴进长图的根源。

        progress 是 0..1 的进度（None = 拿不到真值，画成滚动的条纹）；按钮在
        状态条右端，悬停时变亮。按钮和进度条都只占状态条，不碰截图区。
        """
        bw, pad_top = 3, 38
        W = w + bw * 2
        H = h + pad_top + bw * 2
        pal = self.pal
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        bar_h = pad_top - 6
        if side == "top":
            cy = pad_top + bw      # 截图区顶边；上边框留在它上面 bw 行
            bar = [0, 0, W - 1, bar_h]
        else:
            cy = bw * 2            # 上面同样要让出 bw 行给上边框
            bar = [0, H - bar_h - 1, W - 1, H - 1]
        by = bar[1]
        d.rounded_rectangle(bar, radius=9, fill=pal["bar_bg"] + (240,))
        # 取消按钮：贴状态条右端
        btn_w, btn_h = 58, bar_h - 12
        bx1 = W - 8
        bx0 = bx1 - btn_w
        by0 = by + 5
        btn = (bx0, by0, btn_w, btn_h)
        d.rounded_rectangle([bx0, by0, bx1 - 1, by0 + btn_h - 1], radius=6,
                            fill=(pal["cancel_hover"] if hover
                                  else pal["cancel_bg"]))
        label = T("long_cancel_btn")
        fb = _font(12)
        tb = d.textbbox((0, 0), label, font=fb)
        d.text((bx0 + (btn_w - (tb[2] - tb[0])) // 2,
                by0 + (btn_h - (tb[3] - tb[1])) // 2 - tb[1]),
               label, font=fb, fill=(255, 255, 255))
        # 状态文字：给按钮让出位置，窄框自动缩字号
        f = _font_fit(d, text, W - 20 - btn_w - 10)
        tb = d.textbbox((0, 0), text, font=f)
        d.text((10, by + (bar_h - (tb[3] - tb[1])) // 2 - tb[1] - 3), text,
               font=f, fill=pal["bar_text"])
        # 进度条：贴在状态条最底下 3 行，文字和按钮都不占这一条
        py0, py1 = by + bar_h - 6, by + bar_h - 3
        px0, px1 = 8, W - 9
        d.rectangle([px0, py0, px1, py1], fill=pal["bar_track"])
        if progress is not None:
            pw = int((px1 - px0) * max(0.0, min(1.0, float(progress))))
            if pw > 0:
                d.rectangle([px0, py0, px0 + pw, py1], fill=ACCENT + (255,))
        else:
            # 拿不到真值（滚轮通道 / 自绘窗口）：画一组向右滚的斜条纹，
            # 至少让人看得出「它还在跑」，而不是卡住了
            phase = int(time.time() * 36) % 26
            x = px0 - 26 + phase
            while x < px1:
                x0, x1 = max(px0, x), min(px1, x + 12)
                if x1 > x0:
                    d.rectangle([x0, py0, x1, py1], fill=ACCENT + (255,))
                x += 26
        # 红框必须画在截图区**外面**：PIL 的描边是向内生长的，若从 cy 起画，
        # 上边那 bw 行正好压住截图区第 1~bw 行；下边同理压住最后几行。
        # 结果就是每一段条带的首/尾都带一条红线（向下时 sb=0 尤其明显）。
        d.rectangle([0, cy - bw, W - 1, cy + h + bw - 1],
                    outline=ACCENT + (255,), width=bw)
        return img, cy, btn

    @staticmethod
    def _bar_side(rect, vy, vh):
        """状态条放上边还是下边：只选「外面真有地方」的那一侧。"""
        x, y, w, h = rect
        if y - 41 >= vy:
            return "top"
        if y + h + 41 <= vy + vh:
            return "bottom"
        return "top"          # 两边都没地方：贴屏幕顶，至少不盖住内容下沿

    def _show_long_frame(self, rect, side="top"):
        x, y, w, h = rect
        bw = 3
        img, cy, btn = self._build_long_frame(w, h, T("long_pick"), side)
        px, py = x - bw, y - cy
        hwnd = self._create_window(
            img.width, img.height, px, py,
            WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TOOLWINDOW
            | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT,
            None, title="SnipToolLongFrame",
        )
        if not hwnd:
            return None
        self._paint(hwnd, img, px, py)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        self._keep_input_on_top()
        self.long_frame_hwnd = hwnd
        self._long_frame_state = dict(rect=rect, text=T("long_pick"),
                                      side=side, progress=None)
        # 按钮矩形存**窗口客户区坐标**：WM_LBUTTONDOWN 给的就是客户区坐标，
        # 存屏幕坐标还得每次换算，容易错。
        self._long_btn_rect = tuple(btn)
        self._long_btn_hover = False
        return hwnd

    def _update_long_frame(self, hwnd, rect, text, side="top", progress=None):
        if not hwnd or not user32.IsWindow(hwnd):
            return
        x, y, w, h = rect
        bw = 3
        img, cy, btn = self._build_long_frame(w, h, text, side, progress,
                                              self._long_btn_hover)
        px, py = x - bw, y - cy
        self._paint(hwnd, img, px, py)
        self._long_frame_state = dict(rect=rect, text=text, side=side,
                                      progress=progress)
        self._long_btn_rect = tuple(btn)

    def _long_btn_hit(self, pt):
        """pt 是窗口客户区坐标；命中取消按钮返回 True。"""
        r = self._long_btn_rect
        if not r:
            return False
        return (r[0] <= pt[0] < r[0] + r[2]
                and r[1] <= pt[1] < r[1] + r[3])

    def _long_frame_click(self, pt):
        """长截图提示框上点「取消」：等价于按 Esc。"""
        if self._long_btn_hit(pt):
            self._long_cancel = True
            log("long cancel by button")
            return True
        return False

    def _long_frame_hover(self, pt):
        """鼠标在提示框上移动：按钮悬停态变化时重画一次。"""
        hot = self._long_btn_hit(pt)
        if hot == self._long_btn_hover:
            return
        self._long_btn_hover = hot
        st = self._long_frame_state
        if st and self.long_frame_hwnd:
            self._update_long_frame(self.long_frame_hwnd, st["rect"],
                                    st["text"], st["side"], st["progress"])

    @staticmethod
    def _destroy_long_frame(hwnd):
        if hwnd:
            try:
                if user32.IsWindow(hwnd):
                    user32.DestroyWindow(hwnd)
            except Exception:
                pass

    def _snap_box(self, rect):
        """把框的上下边挪到最近的行间空隙，避免把一行字切成两半。

        只在 ±10px 内找一条「几乎没有起伏」的行（行距的空隙），找不到就
        原样返回。这一步发生在框显示之前，用户看得见；而且最多挪 10px，
        不会改变「截哪块」的意思，只是让首尾行保持完整。
        """
        if not self.full:
            return rect
        x, y, w, h = rect
        rw = min(w, self.full.width - (x - self.vx))
        if rw < 8:
            return rect
        bw, bh = self.full.size

        def blank(sy):
            ry = sy - self.vy
            if ry < 0 or ry >= bh:
                return False
            row = self.full.crop((x - self.vx, ry,
                                  x - self.vx + rw, ry + 1)).convert("L")
            vals = list(row.getdata())
            if not vals:
                return False
            # 真正的行间空隙：整行几乎纯浅色。阈值必须比抗锯齿的浅灰更严，
            # 否则会把「字的顶边那一行」当成空隙，切出来还是半截字。
            return (max(vals) - min(vals)) < 10 and min(vals) > 170

        top, bot = y, y + h
        for d in range(0, 17):
            if blank(top - d):
                top -= d
                break
        for d in range(0, 17):
            if blank(bot + d):
                bot += d
                break
        if (bot - top) < 48:
            return rect
        if (top, bot) != (y, y + h):
            log("long box snap %d->%d / %d->%d" % (y, top, y + h, bot))
        return (x, top, w, bot - top)

    def _clip_rect(self, rect):
        """把 (x, y, w, h) 裁到虚拟屏幕内；裁完太小返回 None。"""
        x, y, w, h = rect
        x1, y1 = max(x, self.vx), max(y, self.vy)
        x2, y2 = min(x + w, self.vx + self.vw), min(y + h, self.vy + self.vh)
        if (x2 - x1) < 48 or (y2 - y1) < 48:
            return None
        return (x1, y1, x2 - x1, y2 - y1)

    @staticmethod
    def _client_rect(hwnd):
        """窗口客户区的屏幕矩形 (x, y, w, h)：不含标题栏和边框。"""
        try:
            r = wintypes.RECT()
            if not user32.GetClientRect(hwnd, ctypes.byref(r)):
                return None
            pt = POINT(0, 0)
            if not user32.ClientToScreen(hwnd, ctypes.byref(pt)):
                return None
            w, h = int(r.right), int(r.bottom)
            if w < 48 or h < 48:
                return None
            return (int(pt.x), int(pt.y), w, h)
        except Exception:
            return None

    @staticmethod
    def _render_rect(hwnd):
        """Chromium/CEF：渲染子窗口就是页面视口，连工具栏都不含。

        这是「确定性」的边界来源——比事后从像素里猜哪几行是地址栏可靠得多。
        找不到就返回 None，由调用方退回客户区。
        """
        found = []
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(h, l):
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, cls, 128)
            if cls.value == "Chrome_RenderWidgetHostHWND":
                r = wintypes.RECT()
                if user32.GetWindowRect(h, ctypes.byref(r)):
                    w, hh = int(r.right - r.left), int(r.bottom - r.top)
                    if w >= 160 and hh >= 160:
                        found.append((w * hh,
                                      (int(r.left), int(r.top), w, hh)))
            return True
        try:
            user32.EnumChildWindows(hwnd, CB(cb), 0)
        except Exception:
            return None
        if not found:
            return None
        found.sort(reverse=True)
        return found[0][1]

    def _prefill_long(self):
        """空格：先给出一个「看得见、拖得动」的长截图框，不直接开截。

        框只决定截多大；往哪儿滚仍由 find_scroll_target 按框中心做确定性
        查找。框画在屏幕上，觉得不对可以拖——这比让算法在后台决定一切
        要可靠得多，也是 ShareX / eSearch 一致的做法。
        """
        if not self.long_enabled:
            self._flash_hint(T("hint_long_off"))
            return
        if self.long_rect:
            return
        if not self.hover_rect or (self.hover and self.hover[0] is None):
            # 桌面整屏没有可滚动的内容，明确提示而不是静默无反应
            self.hint_note = T("toast_long_need")
            self.hint_note_until = time.time() + 2.6
            self.need_render = True
            return
        x1, y1, x2, y2 = self.hover_rect
        base = self._clip_rect((x1, y1, x2 - x1, y2 - y1))
        if not base:
            self.hint_note = T("toast_long_need")
            self.hint_note_until = time.time() + 2.6
            self.need_render = True
            return
        # 只驱动应用自己的滚动接口。找不到就当场说明白——绝不去模拟滚轮，
        # 那东西在游戏里可能被反作弊当成外部输入。
        target, trect, kind = find_scroll_target(
            base, self.hover[0] if self.hover else None)
        if not target:
            self.hint_note = T("toast_long_unsupported")
            self.hint_note_until = time.time() + 3.0
            self.need_render = True
            log("long unsupported, cls=%s"
                % (self.hover[3] if self.hover else "?"))
            return
        # 预填框：带 WS_VSCROLL 的控件本身就是内容区（状态栏在它外面）；
        # 自绘窗口没有这种控件，退一步用客户区，标题栏和边框先排除掉。
        rect = trect
        if kind == "wheel":
            root = user32.GetAncestor(target, 2) or target
            rect = (self._render_rect(root)
                    or self._client_rect(root) or trect)
        rect = self._clip_rect(rect) or base
        rect = self._snap_box(rect)
        try:
            cur = POINT()
            user32.GetCursorPos(ctypes.byref(cur))
            anchor = (int(cur.x), int(cur.y))
        except Exception:
            anchor = None
        log("long target=%s kind=%s rect=%s prefill=%s cls=%s"
            % (target, kind, trect, rect, self.hover[3] if self.hover else "?"))
        self.long_pending = (target, trect,
                             self.hover[2] if self.hover else "", kind, anchor)
        self.long_rect = rect
        self.long_prefill = rect
        self.long_edited = False
        self.need_render = True

    def _confirm_long(self):
        """回车 / 再按空格：按屏幕上的这个框开截。"""
        if not self.long_rect or not self.long_pending:
            return
        target, trect, title, kind, anchor = self.long_pending
        self.long_job = (self.long_rect, target, trect, title, kind,
                         self.long_edited, anchor, 0)
        log("long pick rect=%s exact=%s" % (self.long_rect, self.long_edited))
        self.action = "long"
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)

    def _cancel_long_pick(self):
        self.long_rect = None
        self.long_pending = None
        self.long_prefill = None
        self.long_edited = False
        self.need_render = True

    def _run_long_capture(self, job):
        """长截图入口：窗口置前 -> 挂提示条 -> 交给 LongShot 跑。

        真正的拼接逻辑在 LongShot 里（不碰 Win32），这里只负责把窗口弄到
        前台、把提示条挂上、跑完把图存下来。
        """
        rect, target, trect, title, kind, exact, anchor, direction = job
        if trect:
            # 只做边界求交：用户框到滚动控件外面时不越界，但**绝不**用
            # 控件的整块矩形盖掉用户框的位置——那正是过去「总是整窗截图」
            # 的原因，也是工具栏/状态栏被逐段贴进长图的源头。
            rx = max(rect[0], trect[0])
            ry = max(rect[1], trect[1])
            rr = min(rect[0] + rect[2], trect[0] + trect[2])
            rb = min(rect[1] + rect[3], trect[1] + trect[3])
            if rr - rx >= 48 and rb - ry >= 48:
                rect = (rx, ry, rr - rx, rb - ry)
        x, y, w, h = rect
        if w < 48 or h < 48:
            self.show_toast(T("toast_long_fail"), 2.6)
            return
        # 提示条只挑「截图区外面真的有地方」的一侧，绝不靠缩小截图区来腾位置
        side = self._bar_side(rect, self.vy, self.vh)
        log("long start rect=%s title=%s side=%s exact=%s"
            % (rect, _safe_title(title), side, exact))
        # 截图期间窗口得在前台，否则 BitBlt 抓到的是被挡住的内容
        try:
            holder = user32.GetAncestor(target, 2) or target
            if user32.IsIconic(holder):
                user32.ShowWindow(holder, SW_RESTORE)
            ok = force_foreground(holder)
            log("long foreground ok=%s fg=%s target=%s holder=%s"
                % (ok, user32.GetForegroundWindow(), target, holder))
        except Exception:
            pass
        # 别带着还按着的空格进长截图：空格在大多数窗口里等于翻一页，
        # 页面会在「抓第一帧」和「发第一次滚动」之间偷偷滚一屏，直接拼断
        t0 = time.time()
        while (user32.GetAsyncKeyState(VK_SPACE) & 0x8000) and time.time() - t0 < 1.0:
            time.sleep(0.02)
        time.sleep(0.2)

        frame = self._show_long_frame(rect, side)
        self._long_cancel = False
        # 丢掉进入长截图之前排队的热键消息：否则启动时那一下 Ctrl+Alt+A
        # 会在第一帧就被当成「再按一次 = 完成」，看起来就是一点就断
        drain = MSG()
        while user32.PeekMessageW(ctypes.byref(drain), None, 0, 0, PM_REMOVE):
            if (not drain.hwnd and drain.message == WM_HOTKEY
                    and int(drain.wParam) == 1):
                continue
            user32.TranslateMessage(ctypes.byref(drain))
            user32.DispatchMessageW(ctypes.byref(drain))

        ad = _LongAdapter(self, rect, target, frame, side,
                          x - self.vx, y - self.vy, kind, anchor)
        shot = LongShot(ad, w, h, exact=exact, direction=direction,
                        auto_save=True)
        try:
            ad.grab()
            if ad.black:
                # 独占全屏 DirectX 窗口 BitBlt 只能拿到全黑，先认出来再动手，
                # 别对着游戏乱发滚轮还存一张废图
                self.show_toast(T("toast_long_black"), 3.6, level="fail")
                return
            out = shot.run()
        except Exception:
            log("long run error:\n" + traceback.format_exc())
            out = None
            shot.reason = "error"
        finally:
            ad.close()            # 卸载键盘钩子，避免影响全局输入
            self._destroy_long_frame(frame)
            self.long_frame_hwnd = None
            self._long_btn_rect = None
            self._long_frame_state = None
            self._long_btn_hover = False
            self._long_cancel = False

        if out is None:
            log("long aborted reason=%s" % shot.reason)
            if shot.reason in ("esc", "esc_auto"):
                self.show_toast(T("toast_long_cancel"), 1.6)
            else:
                self.show_toast(T("toast_long_fail"), 2.8, level="fail")
            return
        # 结束原因一定要说出来，否则用户只看到「突然停了」
        note = ""
        level = "ok"
        if not shot.parts:
            note = T("toast_long_single")
            level = "warn"
        elif shot.limit:
            note = T("toast_long_limit")
            level = "warn"
        elif shot.gaps >= 3:
            note = T("toast_long_gaps", n=shot.gaps)
            level = "warn"
        elif shot.reason == "timeout":
            note = T("toast_long_timeout")
            level = "warn"
        elif shot.reason == "unverified":
            note = T("toast_long_unverified")
            level = "warn"
        self._save_image(out, note, level=level, long=True)

    # ------------------------------------------------------------ 消息处理
    @staticmethod
    def _xy(lparam):
        v = int(lparam) & 0xFFFFFFFF
        x = v & 0xFFFF
        y = (v >> 16) & 0xFFFF
        if x & 0x8000:
            x -= 0x10000
        if y & 0x8000:
            y -= 0x10000
        return x, y

    def _handle(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_HOTKEY:
                if wparam == 1:
                    self.start_capture()
                elif wparam == 2:
                    self.quit()
                return 0

            if (self.tray_watch_msg and msg == self.tray_watch_msg
                    and hwnd and hwnd == self.tray_watch_hwnd):
                self._on_taskbar_created()
                return 0

            if msg == WM_TRAY and hwnd and hwnd == self.tray_hwnd:
                event = int(lparam) & 0xFFFF
                if event == WM_RBUTTONUP:
                    self._show_tray_menu()
                elif event == WM_LBUTTONDBLCLK:
                    self.start_capture()
                return 0

            if msg == WM_ALREADY_RUNNING:
                self.show_toast(T("toast_running", hk=self.hotkey_label), 2.0)
                return 0

            if msg == WM_OPEN_SETTINGS:
                self.open_settings()
                return 0

            if hwnd and hwnd == self.dlg_hwnd:
                if msg == WM_COMMAND:
                    self._dlg_on_command(int(wparam) & 0xFFFF)
                    return 0
                if msg == WM_KEYDOWN:
                    if self._dlg_on_key(int(wparam)):
                        return 0
                if msg == WM_CLOSE:
                    self._dlg_close()
                    return 0
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            if msg == WM_SETCURSOR and hwnd == self.hwnd and self.hcursor:
                user32.SetCursor(self.hcursor)
                return 1

            # 长截图提示框：只响应「取消」按钮的点击和悬停。
            # 其它消息照常交给 DefWindowProc，别在这里乱吞。
            if hwnd and hwnd == self.long_frame_hwnd:
                if msg == WM_LBUTTONDOWN:
                    self._long_frame_click(self._xy(lparam))
                    return 0
                if msg == WM_MOUSEMOVE:
                    self._long_frame_hover(self._xy(lparam))
                    return 0

            if hwnd == self.hwnd and self.hwnd:
                if msg == WM_LBUTTONDOWN:
                    pt = self._xy(lparam)
                    self.mouse_pt = pt
                    if self.sel:
                        hit = self._toolbar_hit(pt)
                        if hit:
                            self._on_toolbar(hit)
                            return 0
                        hd = self._handle_hit(pt)
                        if hd:
                            # 命中手柄或框内：这是「调整已有选区」，不是重画
                            self.drag_kind = hd
                            self.drag_start = pt
                            self.drag_sel0 = tuple(self.sel)
                            self.press_pt = pt
                            self.start_pt = pt
                            self.cur_pt = pt
                            self.dragging = True
                            self.drag_mode = True
                            self.need_render = True
                            return 0
                        # 点在按钮外：当作重新画框；先把悬停窗口刷成当前点
                        # 下的窗口，否则松手时会选中「上一次」那个窗口
                        self.sel = None
                        self.sel_kind = ""
                        self.tb_hover = None
                        self._update_hover(pt)
                    self.press_pt = pt
                    self.start_pt = pt
                    self.cur_pt = pt
                    self.dragging = True
                    self.drag_mode = False
                    if self.long_rect:
                        # 已在选框阶段：这一拖是「改框」，先把旧框收起来
                        self.long_rect = None
                    self.need_render = True
                    return 0
                if msg == WM_MOUSEMOVE:
                    pt = self._xy(lparam)
                    self.mouse_pt = pt
                    if self.dragging and self.drag_kind:
                        self.cur_pt = pt
                        self._drag_sel(pt)
                        self.need_render = True
                        return 0
                    if self.dragging:
                        self.cur_pt = pt
                        # 超过阈值才算拖拽，否则松手时就按「单击截窗口」处理
                        if not self.drag_mode and self.press_pt:
                            if (abs(pt[0] - self.press_pt[0]) > 4
                                    or abs(pt[1] - self.press_pt[1]) > 4):
                                self.drag_mode = True
                        self.need_render = True
                    elif self.sel:
                        hit = self._toolbar_hit(pt)
                        if hit != self.tb_hover:
                            self.tb_hover = hit
                            self.need_render = True
                    elif self.long_rect:
                        pass          # 框已定：不再跟着鼠标改高亮，免得看花眼
                    else:
                        self._update_hover(pt)
                    # 放大镜跟着光标走：每帧都要重画（内容变了，位置也变了）
                    if self._mag_want():
                        self.need_render = True
                    return 0
                if msg == WM_LBUTTONUP:
                    if self.dragging and self.drag_kind:
                        # 调整选区结束：框保留，等用户点按钮或按回车
                        self.dragging = False
                        self.drag_kind = None
                        self.need_render = True
                        return 0
                    if self.dragging:
                        self.cur_pt = self._xy(lparam)
                        was_drag = self.drag_mode
                        self.dragging = False
                        if self.long_pending:
                            # 选框阶段：拖出来的框就是最终框，松手不截图
                            if was_drag:
                                b = self._bbox()
                                if b and (b[2] - b[0]) >= 48 and (b[3] - b[1]) >= 48:
                                    box = (b[0] + self.vx, b[1] + self.vy,
                                           b[2] - b[0], b[3] - b[1])
                                    self.long_rect = self._snap_box(box)
                                    self.long_edited = True
                                    log("long box by hand rect=%s" % (self.long_rect,))
                                else:
                                    self.long_rect = self.long_prefill
                            else:
                                self.long_rect = self.long_prefill
                            self.drag_mode = False
                            self.need_render = True
                            return 0
                        if was_drag:
                            b = self._bbox()
                            if b and (b[2] - b[0]) >= 8 and (b[3] - b[1]) >= 8:
                                self.sel = (b[0] + self.vx, b[1] + self.vy,
                                            b[2] + self.vx, b[3] + self.vy)
                                self.sel_kind = "drag"
                                self.tb_hover = None
                                self.need_render = True
                                return 0
                            # 太小的拖动：当作没画，留在选区层
                            self.need_render = True
                            return 0
                        if self.hover_rect:
                            self.sel = self.hover_rect
                            self.sel_kind = "window"
                            self.tb_hover = None
                            self.need_render = True
                            return 0
                        # 既没拖动也没命中窗口：留在选区界面，别无声退出
                        self.need_render = True
                        return 0
                    return 0
                if msg == WM_KEYDOWN and wparam in (VK_SPACE, VK_RETURN,
                                                    VK_UP, VK_DOWN,
                                                    VK_LEFT, VK_RIGHT):
                    # 有选区：回车=复制，空格=长截图↓，Shift+空格=长截图↑，
                    #         方向键=微调（1px，Shift=10px，Ctrl=整体移动）
                    # 没选区：空格仍是老的「出预填长截图框」；长截图框已出时
                    #         回车/空格/方向键=确认开截
                    if self.long_rect:
                        self._confirm_long()
                    elif self.sel:
                        if wparam == VK_RETURN:
                            self.action = "copy_sel"
                            user32.DestroyWindow(hwnd)
                        elif wparam in (VK_LEFT, VK_RIGHT, VK_UP, VK_DOWN):
                            shift = bool(user32.GetAsyncKeyState(VK_SHIFT)
                                         & 0x8000)
                            ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL)
                                        & 0x8000)
                            self._nudge_sel(wparam, 10 if shift else 1, ctrl)
                        elif not self.long_enabled:
                            self._flash_hint(T("hint_long_off"))
                        elif user32.GetAsyncKeyState(VK_SHIFT) & 0x8000:
                            self._start_long_from_sel(-1)
                        else:
                            self._start_long_from_sel(1)
                    elif wparam == VK_SPACE:
                        if self.long_enabled:
                            self._prefill_long()
                        else:
                            self._flash_hint(T("hint_long_off"))
                    return 0
                if msg == WM_KEYDOWN and wparam == VK_M:
                    # 放大镜临时开关：只影响本次截图，不写配置
                    self.magnifier = not self.magnifier
                    self._flash_hint(T("mag_on") if self.magnifier
                                     else T("mag_off"))
                    self.need_render = True
                    return 0
                if msg == WM_RBUTTONDOWN:
                    self.cancel_capture()
                    return 0
                if msg == WM_KEYDOWN and wparam == VK_ESCAPE:
                    if self.long_rect:
                        self._cancel_long_pick()
                        return 0
                    self.cancel_capture()
                    return 0

            if msg == WM_DESTROY:
                return 0

            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception:
            log("wndproc error:\n" + traceback.format_exc())
            return 0

    # ------------------------------------------------------------ 主循环
    def _on_hotkey(self, hk_id):
        if hk_id == 1:
            self.start_capture()
        elif hk_id == 2:
            self.quit()

    def loop(self):
        msg = MSG()
        while True:
            try:
                self._loop_once(msg)
            except Exception:
                log("loop error:\n" + traceback.format_exc())
                # 出了任何岔子都先把图层收掉，宁可这次截图作废
                try:
                    self._ov_destroy()
                except Exception:
                    pass
                time.sleep(0.02)

    def _loop_once(self, msg):
        while True:
            got = False
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                got = True
                # 线程消息（hwnd 为空）DispatchMessage 不会送达 WndProc，
                # 热键就是这种消息，必须在这里自己处理。
                if not msg.hwnd:
                    if msg.message == WM_HOTKEY:
                        self._on_hotkey(int(msg.wParam))
                    continue
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

            # 截图窗口被销毁后收尾
            if self.hwnd and not user32.IsWindow(self.hwnd):
                self._on_window_closed()

            # 看门狗：输入窗已经没了，但图层还在 → 立刻清掉。
            # 这是最后一道保险：不管前面哪条路径漏了，图层都不会在桌面上
            # 停留超过一个主循环周期。
            if self._ov and not (self.hwnd and user32.IsWindow(self.hwnd)):
                log("watchdog: layers leaked with no input window, clearing")
                try:
                    self._ov_destroy()
                except Exception:
                    log("watchdog destroy error:\n"
                        + traceback.format_exc())

            # 长截图跑在 WndProc 之外，避免阻塞消息分发
            if self.long_job and not self.hwnd:
                job = self.long_job
                self.long_job = None
                self._run_long_capture(job)

            # 渲染节流
            if self.need_render and self.hwnd:
                now = time.time()
                if now - self.last_render >= 0.012:
                    self.render()
                    self.last_render = now
                    self.need_render = False

            # 托盘图标重试（explorer 刚重启时 Shell 可能还没就绪）
            if self.tray_readd_at:
                self._poll_tray_readd()

            # 提示条：淡入 / 停留 / 淡出 / 弹下一条
            self._toast_tick()

            if not got:
                time.sleep(0.006)

    def quit(self):
        log("quit")
        _mark_run_clean()          # 必须在 _exit 之前，否则每次都算异常退出
        try:
            self._ov_destroy()
        except Exception:
            pass
        _emergency_clear_layers()
        self._hide_toast(clear_queue=True)
        self._remove_tray()
        self._release_dib()
        os._exit(0)

    def run(self):
        self.setup()
        # 先看上次是否异常退出（此时 running.flag 还是上次留下的），再标记本次
        prev_kind, prev_name = _last_run_abnormal(self.cfg)
        _mark_run_start()
        self.register_hotkeys()
        self.setup_tray()
        log("main loop start, tid=%s, lang=%s, dir=%s"
            % (kernel32.GetCurrentThreadId(), LANG,
               _safe_path(self.save_dir, probe=True)))
        if not self.hotkey_snip:
            self.show_toast(T("toast_no_hotkey"), 5)
            log("no hotkey available")
        else:
            self.show_toast(T("toast_ready", hk=self.hotkey_label), 2.4)
        if prev_kind == "crash":
            self.show_toast(T("toast_prev_crash"), 4.5, level="warn")
            self.cfg["diag_seen_crash"] = prev_name
            save_config(self.cfg)
        elif prev_kind == "kill":
            self.show_toast(T("toast_prev_kill"), 4.5, level="warn")
        if "--settings" in sys.argv:
            self.open_settings()
        self.loop()


def _test_page(w, h):
    """造一张「长网页」：每行都有唯一编号，拼错一行立刻对不上。"""
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    try:
        f = _font(12)
    except Exception:
        f = ImageFont.load_default()
    y, n = 0, 0
    while y < h - 18:
        n += 1
        if n % 2 == 0:
            d.rectangle([0, y, w, y + 13], fill=(246, 247, 250))
        d.text((12, y), "row %04d  The quick brown fox jumps over 0123456789" % n,
               font=f, fill=(32, 34, 38))
        d.text((w - 96, y), "#%06d" % n, font=f, fill=(110, 112, 120))
        y += 14
    d.rectangle([0, 0, w - 1, h - 1], outline=(216, 216, 222))
    return img


class _FakePage(object):
    """假窗口：一张超长页面 + 固定页头页脚，滚多少完全由 ppn 决定。"""

    def __init__(self, page, vw, vh, header, footer, ppn=100, start=0,
                 pane_w=0, right=None, pane_x=0):
        self.page = page
        self.vw, self.vh = vw, vh
        self.header, self.footer = header, footer
        self.pane_w = pane_w or 0          # >0 表示只有指定栏目会滚
        self.pane_x = pane_x               # 滚动栏在窗口里的横坐标
        self.right = right                 # 整窗静态背景/侧栏模板
        self.ppn = ppn
        self.max_off = max(0, page.height - vh)
        self.off = max(0, min(self.max_off, start))
        self.text = ""
        self.key0 = None
        self.first = True
        self.last_move = time.time()
        self.enter_after = 0
        self.grabs = 0
        self.scrolls = 0
        self.prev_off = self.off
        self.dir = 1              # 用户选的方向：+1 向下，-1 向上

    def grab(self):
        self.grabs += 1
        if self.pane_w and self.right is not None:
            # 多栏窗口：左边一栏在滚，右边完全不动
            vp = self.right.copy()
            vp.paste(self.page.crop((0, self.off, self.pane_w,
                                     self.off + self.vh)), (self.pane_x, 0))
        else:
            vp = self.page.crop((0, self.off, self.vw, self.off + self.vh)).copy()
        if self.header is not None:
            vp.paste(self.header, (0, 0))
        if self.footer is not None:
            vp.paste(self.footer, (0, self.vh - self.footer.height))
        return vp

    def scroll(self, d, n):
        self.scrolls += 1
        before = self.prev_off = self.off
        self.off = max(0, min(self.max_off, self.off + d * n * self.ppn))
        if self.off != before:
            self.last_move = time.time()

    def status(self, text):
        self.text = text

    def ok(self):
        return True

    def sleep(self, sec):
        pass

    def poll(self):
        # 第一次：模拟用户按下方向键（真机上由 poll() 读方向键边沿）
        if self.first:
            self.first = False
            self.dir = 1 if (self.key0 or "down") == "down" else -1
            return self.key0 or "down"
        # 假窗口没有真人按键：滚到所选方向的尽头就当「用户按了 Enter」收工，
        # 不这么做测试会原地空转（真机上这里等人按键，是有意的）
        if self.dir > 0 and self.off >= self.max_off and self.max_off > 0:
            return "enter"
        if self.dir < 0 and self.off <= 0:
            return "enter"
        if self.enter_after and self.scrolls >= self.enter_after:
            return "enter"
        # 连续两次滚动都没挪动 = 这个窗口到这里就结束了
        if self.scrolls >= 2 and self.off == self.prev_off:
            return "enter"
        return None


def test_long():
    """离线跑完整长截图流程：不注任何输入，纯算法验收。"""
    W, VH = 900, 700
    HDR, FTR = 72, 38
    page = _test_page(W, 4200)
    hdr = Image.new("RGB", (W, HDR), (46, 46, 50))
    d = ImageDraw.Draw(hdr)
    try:
        f = _font(14)
    except Exception:
        f = ImageFont.load_default()
    d.text((14, 22), "FIXED HEADER / tab bar / address bar", font=f,
           fill=(228, 228, 234))
    ftr = Image.new("RGB", (W, FTR), (38, 38, 42))
    d = ImageDraw.Draw(ftr)
    d.text((14, 10), "status bar  FIXED", font=f, fill=(210, 210, 216))
    expect = page.crop((0, HDR, W, page.height - FTR))
    # 长图末尾会把底部固定栏补回来（状态栏只出现一次）
    expect_full = Image.new("RGB", (W, expect.height + FTR))
    expect_full.paste(expect, (0, 0))
    expect_full.paste(ftr, (0, expect.height))
    expect = expect_full

    # 每个用例自带期望图：从当前位置开始，期望就是对应那段切片，而非整页
    def down_expect(start):
        e = page.crop((0, start + HDR, W, page.height - FTR))
        full = Image.new("RGB", (W, e.height + FTR))
        full.paste(e, (0, 0)); full.paste(ftr, (0, e.height))
        return full

    cases = [
        ("原生 一屏约 7 步", dict(ppn=100, start=0), True, down_expect(0), "down"),
        ("慢滚轮 ppn=20", dict(ppn=20, start=0), True, down_expect(0), "down"),
        ("细滚 ppn=48", dict(ppn=48, start=0), True, down_expect(0), "down"),
        ("一格整屏 ppn=1200", dict(ppn=1200, start=0), False, None, "down"),
        ("↓ 从中间开始", dict(ppn=100, start=1500), True, down_expect(1500), "down"),
    ]
    fail = 0
    for name, kw, exact, exp, key in cases:
        ad = _FakePage(page, W, VH, hdr, ftr, **kw)
        ad.key0 = key
        shot = LongShot(ad, W, VH)
        shot.keep_limit = 0.5; shot.step_gap = 0
        try:
            out = shot.run()
        except Exception:
            log("test_long %s crashed:\n%s" % (name, traceback.format_exc()))
            print("%-24s CRASH" % name)
            fail += 1
            continue
        if not exact:
            # 一格滚过整屏是物理上拼不了的，要求它认出来并拒绝拼出假图
            ok = not shot.parts and shot.gaps >= 1
            print("%-24s %s  parts=%d gaps=%d msg=%r"
                  % (name, "OK " if ok else "BAD", len(shot.parts), shot.gaps,
                     ad.text))
            if not ok:
                fail += 1
            continue
        if out is None:
            print("%-24s no image (reason=%s)" % (name, shot.reason))
            fail += 1
            continue
        if False:
            # 一格滚过整屏是物理上拼不了的，要求它认出来并拒绝拼出假图
            ok = not shot.parts and shot.gaps >= 1
            print("%-24s %s  parts=%d gaps=%d msg=%r"
                  % (name, "OK " if ok else "BAD", len(shot.parts), shot.gaps,
                     ad.text))
            if not ok:
                fail += 1
            continue
        ok = out.size == exp.size
        diff = None
        if ok:
            diff = ImageChops.difference(out, exp).getbbox()
            ok = diff is None
        print("%-24s %s  %s parts=%d gaps=%d px/notch=%.1f %s"
              % (name, "OK " if ok else "BAD", out.size, len(shot.parts),
                 shot.gaps, shot.px_per_notch,
                 "" if ok else ("diff=%s" % (diff,))))
        if not ok:
            fail += 1
            try:
                out.save(os.path.join(
                    APP_DIR, "test_fail_%s_%s.png" % (key, kw.get("ppn"))), "PNG")
            except Exception:
                pass
    # 向上截图：从中间位置往上拼，结果应等于「页顶 ~ 当前视口底部」那段
    UP_START = 2400
    up_exp = page.crop((0, 0, W, UP_START + VH))
    ad = _FakePage(page, W, VH, None, None, ppn=100, start=UP_START)
    ad.key0 = "up"
    shot = LongShot(ad, W, VH)
    shot.keep_limit = 0.5; shot.step_gap = 0
    out = shot.run()
    ok = (shot.dir == -1 and out is not None and out.size == up_exp.size
          and ImageChops.difference(out, up_exp).getbbox() is None)
    print("%-24s %s  dir=%d size=%s gaps=%d"
          % ("↑ 从中间往上", "OK " if ok else "BAD", shot.dir,
             out.size if out else None, shot.gaps))
    if not ok:
        fail += 1

    # 不滚的窗口：应该老老实实报「不响应自动滚动」，不能崩
    ad = _FakePage(page, W, VH, hdr, ftr, ppn=0, start=0)
    ad.enter_after = 2
    shot = LongShot(ad, W, VH)
    shot.keep_limit = 0.5; shot.step_gap = 0
    out = shot.run()
    ok = not shot.parts and ad.text in (T("long_noscroll"), T("long_edge_down"))
    print("%-24s %s  msg=%r" % ("ppn=0 (不动)", "OK " if ok else "BAD", ad.text))
    if not ok:
        fail += 1

    # 多栏窗口：只有左边 340px 那栏会滚（聊天类应用这种左右分栏）
    PANE = 340
    right = Image.new("RGB", (W, VH), (243, 244, 247))
    d = ImageDraw.Draw(right)
    d.rectangle([PANE, 0, W, VH], fill=(238, 240, 244))
    d.text((PANE + 30, 40), "STATIC RIGHT PANEL", font=f, fill=(120, 124, 132))
    for i in range(12):
        d.rectangle([PANE + 20, 90 + i * 40, W - 20, 110 + i * 40],
                    outline=(180, 184, 190))
    page2 = _test_page(PANE, 4200)
    exp2 = page2.crop((0, 0, PANE, 4200))
    ad = _FakePage(page2, W, VH, None, None, ppn=100, start=0,
                   pane_w=PANE, right=right)
    shot = LongShot(ad, W, VH)
    shot.keep_limit = 0.5; shot.step_gap = 0
    out = shot.run()
    ok = False
    if out is not None and abs(out.size[0] - PANE) <= 8 and out.size[1] == exp2.height:
        n = min(out.size[0], PANE)
        ok = ImageChops.difference(out.crop((0, 0, n, out.size[1])),
                                   exp2.crop((0, 0, n, exp2.height))).getbbox() is None
    print("%-24s %s  size=%s parts=%d gaps=%d"
          % ("多栏只滚左栏", "OK " if ok else "BAD",
             out.size if out else None, len(shot.parts), shot.gaps))
    if not ok:
        fail += 1
        if out:
            out.save(os.path.join(APP_DIR, "test_fail_pane.png"), "PNG")
            exp2.save(os.path.join(APP_DIR, "test_expect_pane.png"), "PNG")

    # 自绘窗口回归：左侧静态导航 + 中间对话向上滚 + 150px 固定输入框。
    # 识别只应使用活动对话区；输出则保留对话区完整宽度，不能切右侧正文。
    NAV = 180
    PANE = W - NAV
    CHAT_FTR = 150
    page3 = _test_page(PANE, 4200)
    chrome = Image.new("RGB", (W, VH), (243, 244, 247))
    d = ImageDraw.Draw(chrome)
    d.rectangle([0, 0, NAV - 1, VH], fill=(238, 240, 244))
    for i in range(10):
        d.rectangle([18, 80 + i * 48, NAV - 18, 108 + i * 48],
                    outline=(180, 184, 190))
    chat_ftr = Image.new("RGB", (W, CHAT_FTR), (250, 250, 252))
    d = ImageDraw.Draw(chat_ftr)
    d.text((NAV + 30, 30), "FIXED CHAT INPUT", font=f, fill=(80, 84, 92))
    ad = _FakePage(page3, W, VH, hdr, chat_ftr, ppn=100, start=UP_START,
                   pane_w=PANE, right=chrome, pane_x=NAV)
    ad.kind = "wheel"
    ad.key0 = "up"
    shot = LongShot(ad, W, VH)
    shot.keep_limit = 0.5; shot.step_gap = 0
    out = shot.run()
    chat_exp = page3.crop((0, HDR, PANE, UP_START + VH - CHAT_FTR))
    chat_full = Image.new("RGB", (PANE, chat_exp.height + CHAT_FTR))
    chat_full.paste(chat_exp, (0, 0))
    chat_full.paste(chat_ftr.crop((NAV, 0, W, CHAT_FTR)),
                    (0, chat_exp.height))
    ok = False
    diff = None
    if (out is not None and 0 <= shot.x0 <= NAV and shot.x1 == W
            and out.size[1] == chat_full.height):
        dx = NAV - shot.x0
        got = out.crop((dx, 0, dx + PANE, out.size[1]))
        diff = ImageChops.difference(got, chat_full).getbbox()
        ok = diff is None
    print("%-24s %s  size=%s parts=%d gaps=%d output=%d..%d diff=%s"
          % ("自绘对话+固定输入框", "OK " if ok else "BAD",
             out.size if out else None, len(shot.parts), shot.gaps,
             shot.x0, shot.x1, diff))
    if not ok:
        fail += 1
        if out:
            out.save(os.path.join(APP_DIR, "test_fail_wheel_chat.png"), "PNG")
            chat_full.save(os.path.join(APP_DIR, "test_expect_wheel_chat.png"), "PNG")

    print("test_long: %d failed" % fail)
    return 1 if fail else 0


def selftest():
    app = SnipApp()
    app.setup()
    app.register_hotkeys()
    log("selftest hotkeys: snip=%s label=%s quit=%s lang=%s"
        % (app.hotkey_snip, app.hotkey_label, app.hotkey_quit, LANG))

    img = ImageGrab.grab(all_screens=True).convert("RGB")
    log("selftest grab size=%s" % (img.size,))

    os.makedirs(app.save_dir, exist_ok=True)
    probe = img.crop((0, 0, min(320, img.size[0]), min(200, img.size[1])))
    p = os.path.join(APP_DIR, "selftest.png")
    probe.save(p, "PNG")
    ok = copy_image_to_clipboard(probe)
    log("selftest save ok, clipboard=%s, file=%s" % (ok, _safe_path(p)))
    print("grab_size=%s clipboard=%s hotkey=%s lang=%s"
          % (img.size, ok, app.hotkey_label, LANG))
    app._release_dib()
    return 0


if __name__ == "__main__":
    set_dpi_aware()
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    if "--test-long" in sys.argv:
        # 长截图引擎 v2 的验收用例在 tests/offline/verify_adversarial.py；
        # 仓库整理后它是唯一入口，找不到才退回内置的旧场景。
        here = os.path.dirname(os.path.abspath(__file__))
        adv = os.path.join(here, "tests", "offline", "verify_adversarial.py")
        if os.path.isfile(adv):
            import runpy
            try:
                sys.argv = [adv]
                runpy.run_path(adv, run_name="__main__")
            except SystemExit as e:
                sys.exit(e.code or 0)
            sys.exit(0)
        sys.exit(test_long())
    _install_crash_handlers()
    _cfg = load_config()
    if not _cfg.get("log_redacted_v"):
        # 老版本写下的日志里有明文标题；升级后第一次启动就地洗掉
        _changed = _migrate_legacy_log()
        _cfg["log_redacted_v"] = 1
        save_config(_cfg)
        # 迁移函数自己会在文件末尾补一行标记，这里不再重复写
    _boot_log_state(_cfg)
    _lock = acquire_single_instance()
    if _lock is None:
        # 已有实例：把请求转给它
        try:
            old = user32.FindWindowW(SnipApp.CLS, SnipApp.WND_TRAY)
            if old:
                if "--settings" in sys.argv:
                    user32.PostMessageW(old, WM_OPEN_SETTINGS, 0, 0)
                else:
                    user32.PostMessageW(old, WM_ALREADY_RUNNING, 0, 0)
        except Exception:
            pass
        log("another instance is already running, notify and exit")
        sys.exit(0)
    try:
        SnipApp().run()
    except Exception:
        # 这里不再单独写崩溃文件：raise 之后 sys.excepthook 会写，避免重复
        log("fatal:\n" + traceback.format_exc())
        raise
