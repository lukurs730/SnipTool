# -*- coding: utf-8 -*-
"""从 CHANGELOG.md 抽出某个版本的正文，用作 Release 说明。

用法：
    python tools/release_notes.py 1.9.3
    python tools/release_notes.py 1.9.3 --out notes.md

版本号支持 1.9.3 与 1.9.3.0 两种写法；找不到对应小节时退出码 1，
CI 里会因此中断，避免发出一个没有说明的 Release。
"""
import argparse
import io
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHANGELOG = os.path.join(ROOT, "CHANGELOG.md")


def extract(text, version):
    parts = [int(x) for x in version.strip().lstrip("vV").split(".")]
    while len(parts) < 4:
        parts.append(0)
    short = ".".join(str(x) for x in parts[:3])

    head = re.compile(r"^##\s*\[%s\][^\n]*\n" % re.escape(short), re.M)
    m = head.search(text)
    if not m:
        return ""
    start = m.end()
    nxt = re.compile(r"^##\s*\[", re.M).search(text, start)
    body = text[start:nxt.start()] if nxt else text[start:]
    return body.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("version")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    text = io.open(CHANGELOG, encoding="utf-8").read()
    body = extract(text, args.version)
    if not body:
        raise SystemExit("CHANGELOG.md 里没有 %s 这一节" % args.version)

    footer = ("\n\n---\n\n本版本对应的安装包见下方 Assets；"
              "校验和在同名 `.sha256` 文件里。\n")
    out = body + footer

    if args.out:
        io.open(args.out, "w", encoding="utf-8", newline="\n").write(out)
        print("written %s (%d chars)" % (args.out, len(out)))
    else:
        sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
