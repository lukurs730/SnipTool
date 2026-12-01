# -*- coding: utf-8 -*-
"""生成 exe 图标：四角取景框 + 中心点"""
import os
import sys

from PIL import Image, ImageDraw

S = 512
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "sniptool.ico")
PNG = os.path.join(ROOT, "sniptool_icon.png")

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 圆角底（纯色，避免层次块造成接缝）
d.rounded_rectangle([16, 16, S - 16, S - 16], radius=112, fill=(37, 99, 235, 255))

# 四角取景框
margin = 120
arm = 96
w = 26
c = (255, 255, 255, 255)

d.line([(margin, margin), (margin + arm, margin)], fill=c, width=w)
d.line([(margin, margin), (margin, margin + arm)], fill=c, width=w)

d.line([(S - margin, margin), (S - margin - arm, margin)], fill=c, width=w)
d.line([(S - margin, margin), (S - margin, margin + arm)], fill=c, width=w)

d.line([(margin, S - margin), (margin + arm, S - margin)], fill=c, width=w)
d.line([(margin, S - margin), (margin, S - margin - arm)], fill=c, width=w)

d.line([(S - margin, S - margin), (S - margin - arm, S - margin)], fill=c, width=w)
d.line([(S - margin, S - margin), (S - margin, S - margin - arm)], fill=c, width=w)

# 中心点
r = 34
d.ellipse([S // 2 - r, S // 2 - r, S // 2 + r, S // 2 + r], fill=c)

img.save(PNG, "PNG")
img.save(OUT, "ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("icon written:", OUT, os.path.getsize(OUT), "bytes")
