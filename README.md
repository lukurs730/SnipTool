# SnipTool · 轻量 Windows 截图工具

[![Release](https://img.shields.io/github/v/release/lukurs730/SnipTool?sort=semver)](https://github.com/lukurs730/SnipTool/releases/latest)
[![License](https://img.shields.io/github/license/lukurs730/SnipTool)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Windows%207%2B-0078D4)

一个单文件的 Windows 截图工具：全局热键唤起，框选后直接复制或保存，**能在框选区域内自动滚动拼接长图**。
纯 Python + ctypes 直调 Win32，只有一个第三方依赖（Pillow），打包成 32 位单 exe，免安装。

![界面示意](assets/preview.png)

## 功能

- **框选截图**：拖一个框，或把鼠标移到窗口上单击选中整窗；实时显示尺寸。
- **框边工具条**：`复制` / `保存` / `长截图 ↓` / `长截图 ↑` 四个按钮，就在选区边上，不用记快捷键。
- **滚动长截图**：只在你框住的区域里滚动拼接，工具栏、地址栏、状态栏、滚动条天然不会被拍进去。
- **自动停止**：滚到顶/底自动结束，也可以随时按 `Enter` 停下手上的活先保存。
- **三色状态**：绿=每一段都对齐；黄=有段没完全对上（图仍可用）；红=失败，可直接重试。
- **零上传**：没有任何联网代码，日志脱敏后只写本机。

## 下载与运行

到 [Releases](https://github.com/lukurs730/SnipTool/releases/latest) 下载 `SnipTool-<版本>-win32.exe`，
放到任意目录双击即可，**不需要安装、不需要 Python**。首次运行会出现在系统托盘。

> 每个 Release 都附 `.sha256`，可用 `certutil -hashfile SnipTool-x.y.z-win32.exe SHA256` 核对。

### 关于 SmartScreen

exe 没有代码签名（个人项目，证书年费不便宜），所以首次运行 Windows 可能提示
「Windows 已保护你的电脑」。点 **更多信息 → 仍要运行** 即可。

如果你不放心，可以：

1. 用上面的 `.sha256` 校验文件完整性；
2. 或者干脆从源码运行 / 自己构建（见下文），全程可审计。

部分杀软会对 PyInstaller 打包的 exe 报「未知启发式」。源码就在这个仓库里，
`snip.pyw` 一个文件约 5200 行，没有一行网络请求——可以自己搜 `urllib` / `socket` / `requests`。

## 用法

| 操作 | 说明 |
| --- | --- |
| `Ctrl + Alt + A` | 唤起截图（可在设置里改） |
| 拖动 | 自由框选 |
| 单击窗口 | 选中整个窗口（不含标题栏以外的屏幕） |
| `Enter` | 复制选区并退出 |
| `Esc` | 取消 |
| `方向键` | 微调选区：移动离光标最近的那条边 1px（`Shift` = 10px，`Ctrl` = 整体平移） |
| `M` | 临时开关放大镜（只影响本次截图） |
| `空格` | 向下长截图 |
| `Shift + 空格` | 向上长截图 |

框选时鼠标旁会跟一个 **8× 放大镜**（十字准星 + 坐标与色值读数），精确对边时用得上；
选区定好后它会自动收起，不挡工具条。

长截图进行中：

| 操作 | 说明 |
| --- | --- |
| `Enter` 或 `Ctrl+Alt+A` | 停止滚动，把已拼好的部分保存 + 复制 |
| `Esc` 或点提示条上的「取消」 | 放弃，不保存 |

长截图提示条底部有**进度条**：有系统滚动条时按真实滚动位置算百分比，
拿不到真值（浏览器 / Electron）时显示滚动条纹——不会假装知道进度。

长截图结束后会自动保存到「图片\截图」（可改），同时复制到剪贴板，右下角状态点提示结果。

## 长截图是怎么做的

1. **边界**：你框住的矩形就是拼接范围，矩形之外的一切天然被排除；
2. **位移**：有滚动条时直接读滚动条位置（`GetScrollInfo`），必要时绝对定位；
   没有滚动条时用滚轮，并在「已标定的一格像素 ±25%」的窗口里测量；
3. **校验**：每一步贴图前都要通过重叠区校验（≥90% 的行吻合，且吻合率要明显
   高于邻近位移）。校验不过就从基准帧重新量，再不行就**停下并说明原因**——
   宁可少拼一段，也绝不产出错图；
4. **固定栏**：已知位移后，「哪些行/哪些列没跟着滚」是精确解。工具栏、状态栏、
   吸顶条、静态侧边栏会被自动剔除，空白边距不会被误裁。

已知**不行**的情况：

- 独占全屏的游戏、带反作弊注入的程序（拿不到画面或被拒绝注入）；
- 内容完全无差别且周期重复的页面：每一步滚动的位移恰好是内容周期的整数倍时，
  两帧完全一样，像素上无法判断「没滚」还是「滚了一个周期」。这种页面会
  **明确拒绝并只保存当前一屏**，而不是给一张错图；
- 滚动一次跳太远、中间内容直接跳过的页面（会提示「这一步跨太大」）；
- 自绘且不响应滚轮/`WM_VSCROLL` 的控件，只能截当前一屏。

细节见 [`docs/LONG_CAPTURE.md`](docs/LONG_CAPTURE.md)。

## 设置

托盘图标右键 → **设置…**：

- 截图保存位置（`浏览…` 选目录）
- 截图快捷键（点一下，直接按组合键）
- 启用长截图（实验性，可整个关掉，关掉后工具条只剩「复制 / 保存」）
- 深色界面（三态：勾选 = 深色 / 不勾 = 浅色 / 半选 = 跟随系统）
- 记录详细诊断（默认关，开启会记录窗口标题原文，仅本机）
- 导出诊断报告…（生成 zip 到桌面，用来反馈问题）

设置窗口会按显示器缩放（125% / 150%）自动放大，窄屏放不下时整体等比缩小，
不会出现按钮跑到屏幕外的情况。

配置文件与日志都在 `%LOCALAPPDATA%\SnipTool\`：

```
config.json   保存目录、快捷键、开关
snip.log      运行日志（脱敏，2MB 轮转）
```

## 隐私

- **不联网**：程序里没有 HTTP 客户端，不上传截图、日志、任何数据。
- **日志默认脱敏**：窗口标题记成 `#3 len=18`，路径记成 `C:\[3]\Screenshots`，用户名被抹掉。
- **详细诊断是手动开的**，开了会记录标题原文，7 天后自动失效，随时可关。
- 诊断包只写到桌面，导不导出、发给谁，完全由你决定。

完整说明见 [`docs/PRIVACY.md`](docs/PRIVACY.md)。

## 从源码运行

需要 Windows + Python 3.10 以上（开发环境是 3.15）+ Pillow：

```bat
git clone https://github.com/lukurs730/SnipTool.git
cd SnipTool
pip install -r requirements.txt
pythonw snip.pyw
```

或者双击 `start.bat`（会通过 `launch.vbs` 找 `pythonw.exe` 并静默启动）。

改了代码想验证功能没坏：

```bat
python snip.pyw --test-long      :: 长截图算法的离线回归，9 个场景
python tests\offline\verify_settings.py
python tests\offline\verify_long_toggle.py
```

## 自己构建

```bat
pip install -r requirements-dev.txt
pyinstaller --clean --noconfirm --distpath dist --workpath .pyi-build build\SnipTool.spec
```

产物是 `dist\SnipTool.exe`。

**必须用 32 位 Python 构建**（PyInstaller 不能交叉编译，要出 32 位 exe 就得用 32 位解释器）：

```bat
py -3.15-32 -m pip install -r requirements-dev.txt
py -3.15-32 -m PyInstaller --clean --noconfirm --distpath dist --workpath .pyi-build build\SnipTool.spec
```

详细说明（含怎么在 CI 之外验证产物是 32 位）见 [`docs/BUILD.md`](docs/BUILD.md)。

## 项目结构

```
snip.pyw              主程序，单文件（约 5200 行），不拆包
build/SnipTool.spec   PyInstaller 配置，路径全部相对
tests/offline/        纯内存单测，CI 可跑
tests/e2e/            驱动已安装 exe 的端到端脚本（仅维护者本机）
docs/                 架构、长截图原理、构建、排错、隐私
tools/                图标生成、快捷方式生成、版本号工具
```

代码地图（哪一段在第几行、调用链怎么走）见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。

## 常见问题

热键冲突、杀软误报、多屏 DPI、日志在哪、长截图结果不对——先看
[`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md)；还不行就开 issue，
附上「设置 → 导出诊断报告」生成的 zip。

## 贡献

欢迎 issue 和 PR，尤其是「某个程序长截图不对」这类可复现的场景。
提交前请读 [`CONTRIBUTING.md`](CONTRIBUTING.md)（很短）。

## 许可

[MIT](LICENSE)。打包分发的 exe 内含 Pillow / Python 运行时，
相关许可见 [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)。
