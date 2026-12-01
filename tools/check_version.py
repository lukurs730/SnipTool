# -*- coding: utf-8 -*-
"""校验 tag / version_info.txt / CHANGELOG.md 三者一致。

用法：
    python tools/check_version.py v1.9.3
    python tools/check_version.py            # 只查文件之间是否自洽

CI 里 tag 由 workflow 传入；本地发版前建议先跑一次。
"""
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_FILE = os.path.join(ROOT, "version_info.txt")
CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")


def parse_version(text):
    parts = [int(x) for x in text.strip().lstrip("vV").split(".")]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def file_version():
    s = io.open(VERSION_FILE, encoding="utf-8").read()
    m = re.search(r"filevers=\((\d+), (\d+), (\d+), (\d+)\)", s)
    if not m:
        raise SystemExit("version_info.txt 里找不到 filevers=(...)")
    return tuple(int(x) for x in m.groups())


def main():
    fv = file_version()
    short = ".".join(str(x) for x in fv[:3])
    print("version_info.txt: %s (%s)" % (".".join(str(x) for x in fv), short))

    changelog = io.open(CHANGELOG, encoding="utf-8").read()
    if ("## [%s]" % short) not in changelog:
        raise SystemExit("CHANGELOG.md 里没有 '## [%s]' 这一节" % short)
    print("CHANGELOG.md: 有 [%s]" % short)

    if len(sys.argv) > 1:
        tag = sys.argv[1].strip()
        if not tag:
            raise SystemExit("tag 是空字符串")
        if parse_version(tag) != fv:
            raise SystemExit("tag %r 与 version_info.txt %s 不一致"
                             % (tag, ".".join(str(x) for x in fv)))
        print("tag %s: 一致" % tag)

    print("OK")


if __name__ == "__main__":
    main()
