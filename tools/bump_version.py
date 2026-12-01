# -*- coding: utf-8 -*-
"""改版本号：version_info.txt 与 CHANGELOG.md 一起动。

用法：
    python tools/bump_version.py 1.9.4
    python tools/bump_version.py 1.9.4 --date 2026-12-02

只改这两个文件，不提交、不打 tag——提交信息与 tag 由你决定，
再用 tools/check_version.py 或 CI 校验三方一致。
"""
import argparse
import datetime
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_FILE = os.path.join(ROOT, "version_info.txt")
CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")


def parse_version(text):
    parts = [int(x) for x in text.strip().lstrip("vV").split(".")]
    if not 2 <= len(parts) <= 4:
        raise ValueError("版本号应为 1.9.4 或 1.9.4.0 形式：%r" % text)
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("version", help="例如 1.9.4")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    args = ap.parse_args()

    ver = parse_version(args.version)
    ver_str = ".".join(str(x) for x in ver)

    s = io.open(VERSION_FILE, encoding="utf-8").read()
    s = re.sub(r"filevers=\(\d+, \d+, \d+, \d+\)",
               "filevers=(%d, %d, %d, %d)" % ver, s)
    s = re.sub(r"prodvers=\(\d+, \d+, \d+, \d+\)",
               "prodvers=(%d, %d, %d, %d)" % ver, s)
    s = re.sub(r"(StringStruct\('FileVersion', ')[^']*(')",
               r"\g<1>%s\g<2>" % ver_str, s)
    s = re.sub(r"(StringStruct\('ProductVersion', ')[^']*(')",
               r"\g<1>%s\g<2>" % ver_str, s)
    io.open(VERSION_FILE, "w", encoding="utf-8", newline="\n").write(s)
    print("version_info.txt -> %s" % ver_str)

    ch = io.open(CHANGELOG, encoding="utf-8").read()
    short = ".".join(str(x) for x in ver[:3])
    head = "## [%s] - %s" % (short, args.date)
    if head in ch:
        print("CHANGELOG 已有 %s，跳过" % head)
    else:
        block = (head + "\n\n### 新增\n\n- \n\n### 修复\n\n- \n\n")
        anchor = ch.find("\n## [")
        if anchor < 0:
            ch = ch.rstrip() + "\n\n" + block
        else:
            ch = ch[:anchor + 1] + block + ch[anchor + 1:]
        io.open(CHANGELOG, "w", encoding="utf-8", newline="\n").write(ch)
        print("CHANGELOG.md 已插入 %s（记得把空的列表项填掉）" % head)

    print("\n接下来：")
    print("  1. 编辑 CHANGELOG.md 补全内容")
    print("  2. git commit -am \"release: %s\"" % short)
    print("  3. git tag v%s && git push origin main --tags" % short)
    return 0


if __name__ == "__main__":
    sys.exit(main())
