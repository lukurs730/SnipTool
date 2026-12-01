# 测试说明

分两级，边界很清楚：**离线测试**谁都能跑，**端到端测试**只有维护者在本机跑。

## 离线（`tests/offline/`）

纯内存断言，不弹窗、不注入键鼠、不需要安装 exe。CI 跑的就是这一组。

```bat
python snip.pyw --test-long
python tests\offline\verify_settings.py
python tests\offline\verify_long_toggle.py
python tests\offline\verify_diag.py
```

| 脚本 | 验证什么 |
| --- | --- |
| `snip.pyw --test-long` | 长截图拼接算法 9 个场景（单栏、多栏、固定页头页脚、自绘对话、重复内容、反向滚动…），用 `_FakePage` 模拟可滚动页面，不需要真实窗口 |
| `verify_settings.py` | `BROWSEINFOW.pszDisplayName` 字段类型正确、旧写法确实会抛异常、加 `OleInitialize` 后文件夹对话框真能弹出（`--gui` 会真弹，1.5 秒后自动关） |
| `verify_long_toggle.py` | 长截图开关两态下工具条按钮数（4 / 2）、工具条变窄不越界、配置三种读法（`true` / 缺键 / 字符串 `"false"`） |
| `verify_diag.py` | 脱敏函数表驱动用例（中文标题、含引号标题、UNC 路径、含用户名路径）、幂等性、历史日志回扫、日志轮转、zip 内容断言、版本一致 |

`verify_diag.py` 还会检查导出的 zip 里**不出现**用户名与原始窗口标题——这是隐私承诺的可执行版本。

## 端到端（`tests/e2e/`）

驱动**已安装的 exe** 走真实链路（真的热键、真的遮罩窗口、真的滚轮注入），
会占用鼠标键盘若干秒。CI 不跑，普通贡献者也不用跑。

前置：先装好 `SnipTool.exe`，默认找
`%LOCALAPPDATA%\Programs\SnipTool\SnipTool.exe`，可用环境变量覆盖：

```bat
set SNIPTOOL_EXE=D:\tools\SnipTool.exe
set SNIPTOOL_DIR=D:\tools
```

| 脚本 | 验证什么 |
| --- | --- |
| `e2e_installed.py` | 真实长截图全链路：热键 → 拖框/单击 → 空格 → 滚动拼接 → 自动保存。可加 `--title 关键字` 指定目标窗口 |
| `e2e_settings.py` | 设置窗口：点「浏览…」弹出文件夹对话框、取消后不重复弹、改路径点「确定」后 `config.json` 与目录真的变了 |
| `e2e_long_toggle.py` | 关掉长截图后工具条只剩两个按钮、按空格只给提示；再打开能恢复 |
| `e2e_diag.py` | 首次开启详细诊断会弹二次确认、导出 zip 到桌面、解压后零敏感命中 |

这些脚本会临时改配置并在结束时还原。跑之前最好关掉正在编辑的文档——它们会抢焦点。

## 加新测试的原则

- **能离线就离线**：把逻辑抽成纯函数（`find_scroll_shift`、`_redact` 都是这么做的），
  用假数据断言，别为了测试去启动 GUI。
- **e2e 只测"链路通不通"**，不测算法细节——算法细节放离线。
- 断言要能打印失败原因，别只写 `assert x`。
