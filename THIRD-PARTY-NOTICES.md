# 第三方组件与许可

SnipTool 本体以 MIT 许可发布（见 `LICENSE`）。发布出去的 `SnipTool.exe` 是把
Python 运行时、标准库与下面的第三方库一起打包的结果，因此分发 exe 时需要
保留本文件。

---

## 1. Pillow（运行时依赖）

> The Python Imaging Library (PIL) is
>
>     Copyright © 1997-2011 by Secret Labs AB
>     Copyright © 1995-2011 by Fredrik Lundh and contributors
>
> Pillow is the friendly PIL fork. It is
>
>     Copyright © 2010 by Jeffrey 'Alex' Clark and contributors
>
> Like PIL, Pillow is licensed under the open source MIT-CMU License:

By obtaining, using, and/or copying this software and/or its associated
documentation, you agree that you have read, understood, and will comply
with the following terms and conditions:

Permission to use, copy, modify and distribute this software and its
documentation for any purpose and without fee is hereby granted,
provided that the above copyright notice appears in all copies, and that
both that copyright notice and this permission notice appear in supporting
documentation, and that the name of Secret Labs AB or the author not be
used in advertising or publicity pertaining to distribution of the software
without specific, written prior permission.

SECRET LABS AB AND THE AUTHOR DISCLAIMS ALL WARRANTIES WITH REGARD TO THIS
SOFTWARE, INCLUDING ALL IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS.
IN NO EVENT SHALL SECRET LABS AB OR THE AUTHOR BE LIABLE FOR ANY SPECIAL,
INDIRECT OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES WHATSOEVER RESULTING FROM
LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE
OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR
PERFORMANCE OF THIS SOFTWARE.

Pillow 的 wheel 里还捆绑了若干原生库（brotli、freetype、libjpeg-turbo、zlib、
libwebp 等），它们各自的许可全文随 wheel 一起分发，见
`pillow-*.dist-info/licenses/LICENSE`，或
<https://github.com/python-pillow/Pillow/blob/main/LICENSE>。

## 2. PyInstaller（仅构建期使用）

PyInstaller 以 GPL-2.0-or-later 发布，并附带一条**专门允许打包私有/闭源程序**的
例外条款：用 PyInstaller 打出来的 exe 不受 GPL 约束，受约束的只有 PyInstaller
自身与它嵌入的 bootloader。本项目只在构建时使用它，不分发其源码。

- 项目主页：<https://pyinstaller.org/>
- 许可全文：<https://github.com/pyinstaller/pyinstaller/blob/develop/COPYING.txt>

## 3. Python 运行时

exe 内嵌 CPython 解释器与标准库，适用 PSF License Agreement：
<https://docs.python.org/3/license.html>

---

如果你要再分发本项目的 exe，请把本文件一并附上。
