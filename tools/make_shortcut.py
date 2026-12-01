# -*- coding: utf-8 -*-
"""生成 Windows 快捷方式 (.lnk)，不依赖 COM 实例化。

用 shell32.SHParseDisplayNameW 取得真实 ITEMIDLIST，再按
Shell Link Binary File Format 组装，生成的 .lnk 可被资源管理器正常解析。

用法: python make_shortcut.py
"""
import ctypes
import os
import struct
import sys
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "snip.pyw")
ICON = os.path.join(ROOT, "sniptool.ico") + ",0"


def _pythonw():
    """找 pythonw.exe：环境变量优先，其次当前解释器同级，最后扫安装目录。"""
    env = os.environ.get("SNIPTOOL_PYTHONW")
    if env and os.path.isfile(env):
        return env
    cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    if os.path.isfile(cand):
        return cand
    root = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Python")
    if os.path.isdir(root):
        for name in sorted(os.listdir(root), reverse=True):
            cand = os.path.join(root, name, "pythonw.exe")
            if os.path.isfile(cand):
                return cand
    return ""


PYTHONW = _pythonw()

class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]


FOLDERID_DESKTOP = GUID(
    0xB4BFCC3A, 0xDB2C, 0x424C,
    (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))

kernel32 = ctypes.WinDLL("kernel32")

# 快捷方式名称跟随系统语言
try:
    _zh = (kernel32.GetUserDefaultUILanguage() & 0x3FF) == 0x04
except Exception:
    _zh = True
LNK_NAME = "截图工具.lnk" if _zh else "Screenshot Tool.lnk"

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32")

shell32.SHParseDisplayName.restype = ctypes.c_long
shell32.SHParseDisplayName.argtypes = [
    wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    wintypes.ULONG, ctypes.POINTER(wintypes.ULONG),
]
shell32.ILGetSize.restype = wintypes.UINT
shell32.ILGetSize.argtypes = [ctypes.c_void_p]
ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
shell32.SHGetKnownFolderPath.restype = ctypes.c_long
shell32.SHGetKnownFolderPath.argtypes = [
    ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
    ctypes.POINTER(ctypes.c_void_p),
]


def _desktop():
    """桌面真实路径（兼容 OneDrive / 企业重定向），失败再退回 USERPROFILE。"""
    try:
        p = ctypes.c_void_p()
        hr = shell32.SHGetKnownFolderPath(
            ctypes.byref(FOLDERID_DESKTOP), 0, None, ctypes.byref(p))
        if hr == 0 and p.value:
            try:
                return ctypes.wstring_at(p.value)
            finally:
                ole32.CoTaskMemFree(p)
    except Exception:
        pass
    prof = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    cands = [os.path.join(prof, "Desktop")]
    if os.environ.get("OneDrive"):
        cands.insert(0, os.path.join(os.environ["OneDrive"], "Desktop"))
    for cand in cands:
        if os.path.isdir(cand):
            return cand
    return os.path.join(prof, "Desktop")


DESKTOP = _desktop()
LNK_PATH = os.path.join(DESKTOP, LNK_NAME)

CLSID_SHELLLINK = bytes([
    0x01, 0x14, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00,
    0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46,
])

HAS_LINK_TARGET_ID_LIST = 0x00000001
HAS_LINK_INFO = 0x00000002
HAS_NAME = 0x00000004
HAS_WORKING_DIR = 0x00000010
HAS_ARGUMENTS = 0x00000020
HAS_ICON_LOCATION = 0x00000040
IS_UNICODE = 0x00000080


def get_pidl(path):
    pidl = ctypes.c_void_p()
    attrs = wintypes.ULONG()
    hr = shell32.SHParseDisplayName(
        path, None, ctypes.byref(pidl), 0, ctypes.byref(attrs)
    )
    if hr != 0 or not pidl.value:
        raise OSError("SHParseDisplayName failed 0x%08X for %s" % (hr & 0xFFFFFFFF, path))
    size = shell32.ILGetSize(pidl)
    data = ctypes.string_at(pidl, size)
    ole32.CoTaskMemFree(pidl)
    return data


def build_lnk(target, arguments, workdir, icon, description):
    """只写 IDList + 可选参数 + 可选图标。

    实测：一旦附加 NAME_STRING 或 WORKING_DIR 字符串段，shell 解析会错位
    导致参数丢失，因此这里不写这两段。
    """
    pidl = get_pidl(target)

    flags = HAS_LINK_TARGET_ID_LIST | IS_UNICODE
    if arguments:
        flags |= HAS_ARGUMENTS
    if icon:
        flags |= HAS_ICON_LOCATION

    hdr = b""
    hdr += struct.pack("<I", 0x4C)
    hdr += CLSID_SHELLLINK
    hdr += struct.pack("<I", flags)
    hdr += struct.pack("<I", 0x00000020)
    hdr += struct.pack("<Q", 0)
    hdr += struct.pack("<Q", 0)
    hdr += struct.pack("<Q", 0)
    hdr += struct.pack("<I", 0)
    hdr += struct.pack("<i", 0)
    hdr += struct.pack("<I", 1)
    hdr += struct.pack("<H", 0)
    hdr += struct.pack("<H", 0)
    hdr += struct.pack("<I", 0)
    hdr += struct.pack("<I", 0)
    assert len(hdr) == 0x4C

    idlist = struct.pack("<H", len(pidl)) + pidl

    def wstr(text):
        return struct.pack("<H", len(text)) + text.encode("utf-16-le") + b"\x00\x00"

    body = b""
    if arguments:
        body += wstr(arguments)
    if icon:
        body += wstr(icon)
    body += struct.pack("<I", 0)

    return hdr + idlist + body


def main():
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    install_exe = os.environ.get("SNIPTOOL_EXE") or os.path.join(
        local, "Programs", "SnipTool", "SnipTool.exe")
    dev_exe = os.path.join(ROOT, "SnipTool.exe")

    if os.path.isfile(install_exe):
        target, arguments, icon = install_exe, "", ""
        note = "installed exe"
    elif os.path.isfile(dev_exe):
        target, arguments, icon = dev_exe, "", ""
        note = "dev exe"
    elif PYTHONW and os.path.isfile(PYTHONW):
        target, arguments, icon = PYTHONW, '"%s"' % SCRIPT, ICON
        note = "python"
    else:
        print("既没有 SnipTool.exe 也没有 pythonw.exe，无法生成快捷方式")
        return 1

    if not os.path.isdir(DESKTOP):
        print("桌面目录不存在: %s" % DESKTOP)
        return 1

    data = build_lnk(
        target=target,
        arguments=arguments,
        workdir=ROOT,
        icon=icon,
        description="SnipTool 截图工具 (Ctrl+Alt+A)",
    )
    with open(LNK_PATH, "wb") as f:
        f.write(data)
    print("created %s (%d bytes, target=%s)" % (LNK_PATH, len(data), note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
