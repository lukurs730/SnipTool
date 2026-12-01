# 代码地图

`snip.pyw` 是一个约 5200 行的单文件程序。这个文档解决一个问题：
**想改某处，应该看哪一段。**

> 行号以 1.9.3.0 为准。改动代码后会有漂移，用文末的定位命令随时重算。

## 为什么是单文件

- PyInstaller 打 onefile 时，单文件入口最省事，也不会因为相对导入在冻结环境里翻车；
- 用户下载一个 `snip.pyw` 就能读完全部行为，不需要在十几个模块之间跳；
- 代价是文件长——所以用固定格式的分节注释维持结构，节标题一律是
  `# ---------------------------------------------------------------- 名称`。

## 分节表

| 起始行 | 分节 | 里面有什么 |
| --- | --- | --- |
| 1 | 文件头 | 设计说明、依赖、运行方式 |
| 40 | 数据目录 | `_pick_data_dir()`：程序目录 → `%LOCALAPPDATA%\SnipTool` → 用户主目录 |
| 94 | 多语言 | `STRINGS`（zh / en 两份）、`T()`、`_detect_lang()` |
| 291 | 配置 | `load_config()` / `save_config()` / 热键标签格式化 |
| 384 | 脱敏 | `_safe_title` / `_safe_path` / `_redact` / `_clean_historical` / `_migrate_legacy_log` |
| 578 | 日志 | `log()`、2MB 轮转、`_log_head` / `_log_tail` |
| 665 | 崩溃现场 | `faulthandler`、`excepthook`、`running.flag`、`crash-*.txt` |
| 770 | 诊断包 | 桌面定位、`_gather_sysinfo`、`build_report`、`export_diagnostics` |
| 1021 | 常量 | 窗口类名、热键、`WM_*`、`IDC_*`、`VK_*`、工具条尺寸 |
| 1193 | 结构体 | `POINT` / `MSG` / `BITMAPINFO` / `BROWSEINFOW` / `NOTIFYICONDATAW` … |
| 1318 | API 签名 | 所有 `restype` / `argtypes` 声明 |
| 1457 | 窗口枚举 | `KeyHook`（低级键盘钩子）、`run_watching_dialogs`、单实例、DPI、剪贴板、`hit_test_window` |
| 1767 | 窗口识别 | `grab_rect_gdi`、`_class_name`、`_proc_path`、`injection_allowed`、`find_scroll_target` |
| 1876 | 长截图拼接 | `_row_sigs`、`find_scroll_shift`、`refine_shift`、`static_top` / `static_bottom`、`_align_top` |
| 2292 | `LongShot` | 长截图的**引擎**：逐帧抓取、测位移、提交、`build()` 出图 |
| 2956 | `_LongAdapter` | 引擎与真实窗口之间的适配层：注入滚动、发提示、泵消息 |
| 3142 | `SnipApp` | 应用主体：托盘、设置窗口、截图流程、选区渲染、消息循环 |
| 4906 | 测试夹具 | `_FakePage` 模拟可滚动页面 |
| 5002 | `test_long()` | `--test-long` 的 9 个离线场景 |
| 5196 | `selftest()` | `--selftest`：抓屏与剪贴板自检 |

## SnipApp 内部导航

| 行 | 方法 | 职责 |
| --- | --- | --- |
| 3150 | `__init__` | 读配置、注册热键、初始化状态 |
| 3218 | `setup` | 建托盘消息窗口、装键盘钩子 |
| 3260 | `register_hotkeys` | `RegisterHotKey`，失败会降级 |
| 3372 | `_show_tray_menu` | 托盘右键菜单 |
| 3428 | `open_settings` | 设置窗口布局（480×392） |
| 3519 | `_dlg_browse` | 文件夹选择（`SHBrowseForFolder` + COM 初始化） |
| 3563 | `_dlg_ok` | 保存设置、即时生效 |
| 3644 | `_dlg_export` | 导出诊断包，禁用按钮防连点 |
| 3793 | `show_toast` | 右下角提示与状态点（ok / warn / fail） |
| 3842 | `start_capture` | 热键入口：抓全屏 → 建遮罩窗口 |
| 3970 | `_toolbar_layout` | 工具条按钮布局（长截图关掉时只有两个按钮） |
| 4013 | `_draw_toolbar` | 画工具条 |
| 4033 | `render` | 每帧重绘：暗底、选区、红框、尺寸标签、提示 |
| 4108 | `_save_image` | 保存 + 写剪贴板 + toast |
| 4223 | `_on_toolbar` | 工具条点击分发 |
| 4243 | `_start_long_from_sel` | 从选区进入长截图 |
| 4344 | `_show_long_frame` | 长截图期间那条黑色提示条 |
| 4369 | `_snap_box` | 手动框吸附到行间空隙 |
| 4468 | `_prefill_long` | 空格预填：渲染子窗口 → 客户区 → 有滚动条的控件 |
| 4547 | `_run_long_capture` | 长截图主流程（含自动保存） |
| 4656 | `_handle` | 遮罩窗口的消息处理（鼠标、键盘、工具条命中） |
| 4832 | `loop` | `GetMessage` 主循环 |
| 4880 | `run` | 启动顺序：托盘 → 热键 → 提示 → 主循环 |

## 一次截图怎么走

```
RegisterHotKey / WM_HOTKEY
        │  _on_hotkey
        ▼
start_capture ──► ImageGrab 抓全屏 ──► 建置顶透明遮罩窗口
        │                                   │
        │                          WM_MOUSEMOVE / LBUTTONDOWN / LBUTTONUP
        │                                   ▼
        │                            _handle 更新 sel / hover
        │                                   │
        │                              render() 每帧重绘
        │                                   │
        │             ┌─────────────────────┼─────────────────────┐
        │             ▼                     ▼                     ▼
        │       点「复制」           点「保存」            点「长截图」
        │             │                     │                     │
        │             └────────► _save_image ◄──────┐              │
        │                                            │              ▼
        └────────────────────────────────────► _start_long_from_sel
                                                            │
                                                            ▼
                                                   _run_long_capture
                                                            │
                                        _LongAdapter（注入滚动 / 泵消息 / 提示）
                                                            │
                                              LongShot.run → build → _save_image
```

## 三条硬约定

1. **API 签名成对写**。`restype` 与 `argtypes` 少一个，64 位下指针会被截断成
   32 位；在 32 位 Python 上完全看不出来，换台机器就崩。新增 API 一律照抄邻居的写法。
2. **界面文字走 `T()`**。`STRINGS["zh"]` 和 `STRINGS["en"]` 必须同时加键，
   代码里不允许出现中文字面量（注释除外）。
3. **配置键必须能缺**。`load_config()` 的写法是「默认值 → `raw.get(key, 默认)`
   → 类型校验 → 失败回落」。老配置文件里没有新键是常态，不能因此崩掉。

## 想改某处，从哪下手

| 想改的东西 | 看这里 |
| --- | --- |
| 换个默认热键 | `DEFAULT_HOTKEY_MODS` / `DEFAULT_HOTKEY_VK`（常量区）+ `register_hotkeys` |
| 改工具条外观/按钮 | `_toolbar_layout` + `_draw_toolbar` + `_toolbar_hit` |
| 改提示条文案 | `STRINGS` 里的 `long_*` / `hint_*` |
| 拼接不准 | `find_scroll_shift`（找位移）→ `refine_shift`（精修）→ `_commit`（采纳） |
| 判断"固定栏" | `static_top` / `static_bottom`（现在只在预填框里用） |
| 保存路径规则 | `_save_image` + `DEFAULT_SAVE_DIR` |
| 加一个设置项 | `load_config` / `_dlg_ok` / `open_settings` 布局 / `STRINGS` 两份 |
| 加一条日志 | 直接用 `log()`；**不要拼窗口标题和路径原文**，走 `_safe_title` / `_safe_path` |

## 重新生成行号

```bash
grep -n "^# -\{10,\}" snip.pyw        # 分节
grep -n "^class \|^    def \|^def " snip.pyw   # 函数索引
```
