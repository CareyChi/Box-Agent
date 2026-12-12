# 已知缺陷

本文件记录已确认、尚未修复的缺陷，每条写明范围、发现日期、现象、期望行为与影响。修复后从本文件删除。

| 编号 | 范围 | 发现日期 | 现象 | 期望 | 影响 |
| --- | --- | --- | --- | --- | --- |
| B17 | 运行时、Windows | 2026-12-12 | 多处产品代码用 `read_text()`/`open()` 读取 UTF-8 文本且未指定编码，Windows 默认 gbk 时抛 `UnicodeDecodeError`：`plugins/cua/pinned_release.py`、`tools/cua_install.py`、`tools/todo_tool.py`、`_vendor/mac_cua/cua_adapter/`（`cua_adapter.py`、`cua_service.py`）、`skills/` 下 pptx 与 pdf 脚本（`timing_helper.py`、`pdf_figures.py`、`repair.py`、`render_scratch.py`、`fill_fillable_fields.py`、`check_bounding_boxes.py`）。`plugins/repl/documentation.py` 已修复 | 读取项目自带文本资源一律显式 `encoding="utf-8"` | Windows 上相关能力（CUA 安装、待办、PPT 与 PDF 脚本）加载失败 |
| B18 | 测试、Windows | 2026-12-12 | 逐文件全量运行在 Windows 上约 95 个文件失败（851 个用例失败、78 个错误），基线同样失败：测试读取 UTF-8 文件未指定编码（约 32 个文件，另见 B17）、无符号链接权限 WinError 1314（12 个）、`pass_fds` 在 Windows 不受支持、环境变量超 32767 字符、缺 `openpyxl`、`numpy`、`docx`、`tests/test_tool_engine_compatibility.py` 模块级 `read_text()` 导入失败（连带 `test_repl_model_exposure.py` 12 个）、`test_desktop_memory_backend.py` 的预加载超时用例挂起 | 测试按平台正确构造或以具体原因跳过；依赖在开发环境中可用 | Windows 上全量测试不全绿，Linux CI 为准 |
