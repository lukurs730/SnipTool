# 贡献指南

这个项目刻意保持「一个 `snip.pyw` 文件」的形态，改动前请先看几条约定。

## 提 issue

长截图不对时，最有用的信息是**可复现的目标程序**，而不是截图本身：

1. 哪个程序（名称 + 版本，比如 Chrome 138 / 记事本 Win11）；
2. 框选的是哪一块（整个正文？含状态栏？）；
3. 现象（重复、缺一段、黑线、颜色错位），附「设置 → 导出诊断报告」生成的 zip。

诊断包默认脱敏（没有窗口标题原文、没有用户名），可以直接贴。

## 改代码

- **不要拆文件**。单文件是为了 PyInstaller onefile 和「下载即读」；
  结构靠分节注释维持，见 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)。
- **改 Win32 API 签名要成对改**：`restype` / `argtypes` 少了会让 64 位指针被截断，
  在 32 位下不报错、换台机器就崩。
- **界面文字一律走 `T("key")`**，`zh` / `en` 两份都要补，不允许在代码里写死中文。
- **新增配置键必须能容忍缺失**：`load_config()` 里给默认值，读到脏值要回落，
  老 `config.json` 不能因为多一个键就崩。
- **日志不写原文**：标题用 `_safe_title()`，路径用 `_safe_path()`，
  永远不要把窗口标题、完整路径、用户名直接拼进 `log()`。

## 提交前自检

```bat
python snip.pyw --test-long
python tests\offline\verify_settings.py
python tests\offline\verify_long_toggle.py
python tests\offline\verify_diag.py
```

四个都要 0 failed。改了长截图算法的话，再跑一次 `tests/e2e/e2e_installed.py`
（需要先装好 exe）。

## 发版（维护者）

```bat
python tools\bump_version.py 1.9.4      :: 改 version_info.txt + 起 CHANGELOG 条目
git commit -am "release: 1.9.4"
git tag v1.9.4
git push origin main --tags             :: Actions 自动构建并上传 Release
```

`tools/check_version.py` 会校验 tag、`version_info.txt`、`CHANGELOG.md` 三者一致，
CI 里跑的是同一份逻辑。
