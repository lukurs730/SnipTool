## 改了什么

<!-- 一句话说清这个 PR 解决什么问题 -->

## 影响范围

- [ ] 长截图拼接（`find_scroll_shift` / `Refine` / `LongShot`）
- [ ] 选区与工具条（`render` / `_toolbar_*` / `_handle`）
- [ ] 设置窗口 / 配置
- [ ] 日志 / 诊断包
- [ ] 文档 / CI

## 自检

- [ ] `python snip.pyw --test-long` 0 failed
- [ ] `python tests/offline/verify_settings.py` 0 failed
- [ ] `python tests/offline/verify_long_toggle.py` 0 failed
- [ ] `python tests/offline/verify_diag.py` 0 failed
- [ ] 新增的界面文字在 `STRINGS` 的 `zh` / `en` 里都加了
- [ ] 新增的日志没有写窗口标题/路径原文（走 `_safe_title` / `_safe_path`）
- [ ] 新配置键在旧 `config.json` 缺失时不会崩

## 截图 / 对比（长截图类改动请附）

<!-- 改前 / 改后，或离线测试输出 -->
