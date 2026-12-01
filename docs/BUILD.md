# 构建手册

## 为什么必须用 32 位 Python

PyInstaller **不能交叉编译**：用 64 位解释器只能产出 64 位 exe，用 32 位解释器才能
产出 32 位 exe。本项目选 32 位是为了兼容仍在跑 32 位 Windows 的机器
（这类机器装不上 64 位 Python，也就跑不了 64 位 exe）。

判断当前解释器位数：

```bat
python -c "import struct; print(struct.calcsize('P') * 8, 'bit')"
```

打出来的 exe 是不是 32 位，看 PE 头更直接：

```bat
python -c "import struct;b=open('dist/SnipTool.exe','rb').read();o=struct.unpack_from('<I',b,0x3C)[0];print(hex(struct.unpack_from('<H',b,o+4)[0]))"
:: 0x14c = i386（32 位）；0x8664 = x64
```

## 环境准备

### 方式 A：官方安装包（推荐）

1. 到 <https://www.python.org/downloads/windows/> 下载 **Windows installer (32-bit)**；
2. 安装时勾选 `Add python.exe to PATH`；
3. 装依赖：

```bat
py -3.15-32 -m pip install -r requirements-dev.txt
```

`py -0` 可以列出本机所有已安装的版本与位数，确认 `-32` 那一项存在。

### 方式 B：便携版（不改系统环境）

下载 embeddable 包或 nuget 包解压到任意目录，用它自带的 `python.exe` 执行后续命令即可。
本项目开发时用的就是一个 45MB 的便携 32 位 Python（不进仓库，见 `.gitignore`）。

## 构建

```bat
pyinstaller --clean --noconfirm --distpath dist --workpath .pyi-build build\SnipTool.spec
```

产物：`dist\SnipTool.exe`（约 15MB）。本地构建与 CI 用的是**同一条命令、同一个 spec**，
所以两边产物应当只有时间戳差异。

`build/SnipTool.spec` 里没有绝对路径：它用 `SPECPATH` 反推仓库根目录，
换台机器、换个目录都能直接构建。

## 校验产物

```bat
:: 1) 32 位？
python -c "import struct;b=open('dist/SnipTool.exe','rb').read();o=struct.unpack_from('<I',b,0x3C)[0];print(hex(struct.unpack_from('<H',b,o+4)[0]))"

:: 2) 版本资源对不对
powershell -NoProfile -Command "(Get-Item dist\SnipTool.exe).VersionInfo | Format-List FileVersion,ProductVersion,LegalCopyright"

:: 3) 哈希（发 Release 时和 .sha256 对照）
certutil -hashfile dist\SnipTool.exe SHA256
```

## 本地跑测试

```bat
python snip.pyw --test-long
python tests\offline\verify_settings.py
python tests\offline\verify_long_toggle.py
python tests\offline\verify_diag.py
```

`tests/e2e/` 下的脚本要驱动**已安装**的 exe，普通贡献者不用跑；
维护者用 `SNIPTOOL_EXE` 指定 exe 路径即可。

## 常见构建问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `No module named PyInstaller` | 装到了另一个解释器 | 用 `py -3.15-32 -m PyInstaller ...` 显式指定 |
| 产物是 64 位 | 用错解释器 | 见上面的 PE 头校验，CI 里有同样的断言 |
| 打包报 `version file is not valid` | `version_info.txt` 语法被改坏 | 用 `tools/bump_version.py` 改，别手改元组 |
| 杀软把 `dist` 里的 exe 删了 | 启发式误报 | 加目录白名单；已关掉 UPX 降低误报率 |
| 构建后图标是默认的 | `sniptool.ico` 丢了 | `python tools\make_icon.py` 重新生成 |

## 发布

```bat
python tools\bump_version.py 1.9.4
:: 编辑 CHANGELOG.md
python tools\check_version.py v1.9.4
git commit -am "release: 1.9.4"
git tag v1.9.4
git push origin main --tags
```

推 tag 后 GitHub Actions 会自动：断言 32 位 → 跑离线测试 → 打包 → 校验 PE 头 →
生成 `SnipTool-<版本>-win32.exe` 与 `.sha256` → 建 Release。
