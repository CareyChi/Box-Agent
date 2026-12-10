# 已知缺陷

本文件记录已确认、尚未修复的缺陷，每条写明范围、发现日期、现象、期望行为与影响。修复后从本文件删除。

| 编号 | 范围 | 发现日期 | 现象 | 期望 | 影响 |
| --- | --- | --- | --- | --- | --- |
| B03 | 无头模式 | 2026-12-11 | `-p TEXT` 已给出提示文字时，只要 stdin 不是终端仍读 stdin 到结束（`cli.py:3771`）；在 stdin 未关闭的环境（如脚本、Git Bash 后台）中无输出地挂起 | 给出 TEXT 时不读 stdin；只有省略 TEXT 时才从 stdin 读取（与 `--help` 说明一致） | 脚本与自动化调用卡死 |
| B04 | 无头模式、Windows | 2026-12-11 | 在 Git Bash 中以 `-p "计算10+24等于多少"` 调用，会话追踪的 `turn.input` 为乱码；原因未定位（怀疑参数编码路径） | 中文参数原样进入会话与模型请求 | 中文提示可能以错误文本发给模型 |
| B05 | CLI、Windows | 2026-12-11 | `box-agent config --list` 在无 `config.yaml` 且输出为管道时抛出 `UnicodeEncodeError: 'gbk' codec can't encode character '❌'` | 任意控制台编码下正常输出错误信息 | 错误路径崩溃，看不到原本的提示 |
| B06 | 配置、测试隔离 | 2026-12-11 | `BOX_AGENT_HOME` 指向空临时目录后运行 `-p`，报 `Cannot load configuration …: State path is outside BOX_AGENT_HOME` 并退出 | 空的临时用户目录下能以默认 Office 登录运行 | 真实模型联调无法按 R07 隔离写入 |
