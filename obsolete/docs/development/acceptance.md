# 开发与审查验收记录

日期：2026-12-10。开发验收、各轮修复验证和完整审查所用精确 Head 的门禁分别记录，不替代完整审查报告。

## 验收对象

| 对象 | 固定值 |
| --- | --- |
| 原版基线 | `da029d484c86eb83d5af1f55f372170c4fb7df1c` |
| 完整开发源码提交 | `0b63e2de7315b3d8af2ce13f9db768ff3a204ca0` |
| 完整源码 tree | `9d38b3a5edb7efa9d506180e95fac8388f0a5817` |
| 产品目录 `box_agent` tree | `15d30670d32ae75008eb4182b9ba84f21ea526ad` |
| 保留的原版包版本 | `1.0.7` |
| 完整测试及安装环境 | Linux、Python 3.12.16、锁定依赖 |
| 最低版本兼容环境 | Python 3.10、锁定开发依赖 |

首次验收的文档提交没有改变上述开发快照的产品目录；首轮修复使用后文单独记录的源码。通过 GitHub Git-data API 发布时，远端提交与本地开发历史的提交 SHA 可以不同；发布步骤必须逐个核对 blob SHA，并确认完整 tree 与本地提交完全相同。

## 验证结果

| 检查 | 结果 | 说明 |
| --- | --- | --- |
| 原版完整测试 | 15,653 passed / 460 skipped / 27 failed | 原版基线，490.68 秒 |
| 开发完成后的完整测试 | 15,814 passed / 460 skipped / 27 failed | 450.98 秒，失败 ID 与原版集合完全相同 |
| Python 3.10 聚焦兼容测试 | 873 passed | 108.61 秒 |
| Python 3.10 包编译 | 通过 | `python -m compileall -q box_agent` |
| 独立离线 ACP harness | 243 passed | 12.83 秒 |
| 独立 wheel/sdist 构建 | 通过 | 从固定 Git archive 构建 |
| 全新非 editable 安装及依赖检查 | 通过 | 78 个包兼容 |
| 仓库外真实进程探针 | 6 项通过 | 导入、帮助、Agent、设置、会话、HTTP/SSE |

27 项完整测试失败的名称及原始原因见 [baseline-validation.md](baseline-validation.md)。本环境对 Jupyter 子进程的网络接口查询，以及演示文稿工作进程的部分系统操作返回 `Operation not permitted`。没有修改这些原生实现或跳过断言来制造全绿结果。新增 CI 在正常 GitHub runner 上执行原生完整测试及 ACP harness。

前一开发快照曾出现 3 项可选 compaction port 合约失败，以及 6 项演示文稿 stderr/JSON 解析失败。前 3 项已通过开发阶段的合约修正和回归验证；后 6 项在针对性运行和最终独立完整运行中均未复现。最终运行增加了只在 JSON 解码异常时记录输入尾部的 scratch pytest 诊断插件，没有修改产品和测试判断。

### 完整测试命令

在安装全部锁定 extras 的 Python 3.12 环境运行：

```bash
PYTHONPATH=. python -m pytest tests/ -q --tb=short \
  -n auto --maxprocesses=4 --dist=loadfile --durations=15 \
  --deselect tests/test_mcp.py::test_connection_timeout_on_unreachable_server
```

原版与开发版采用同一条测试命令；该不可达服务器用例的排除属于两次运行共同的网络环境条件。最终运行另通过 `-p box_acceptance_diagnostics` 加载上述独立诊断插件。

### 最低 Python 版本命令

```bash
PYTHONPATH=. python -m pytest -q --tb=short \
  tests/test_cli*.py tests/test_terminal_*.py tests/test_agent_profiles_cli.py \
  tests/test_context_control.py tests/test_session_control.py \
  tests/test_runtime_integration.py tests/test_auth*.py \
  tests/test_reasoning_effort.py tests/test_model_profiles.py \
  tests/test_session_log.py tests/test_agent_session.py \
  tests/test_agent_run_options.py tests/test_kernel_compatibility.py \
  tests/test_user_paths.py tests/test_system_prompt_contract.py \
  tests/test_stable_request_prefix.py
```

### ACP 命令

```bash
PYTHONPATH=.:test_workspace/acp_eval/src python -m pytest \
  test_workspace/acp_eval/tests -q --tb=short \
  -n auto --maxprocesses=2 --dist=load
```

## 可观察行为

- 原生固定 system/analysis/code prompt、`session_prompts.py`、`client_info.py` 五个文件与基线逐字节相同；原有五个 entrypoint 名称和映射保持不变。鉴权及模型兼容测试另检查原生 provider 请求结构和请求头。
- 全新终端默认 `hybrid`，包含 `original`、`clawcode`、`codex`、`hybrid`；自定义 Agent、保存默认值、无头指定、会话快照恢复均有直接测试。
- 默认从本机 Office 的 `auth.json` 共享现有登录，默认 endpoint 为 `https://xiaohuanxiong.com/api/web/llm/v2`、provider 为 `openai`；既有明确的其他 provider 配置仍生效。测试使用临时目录和合成凭据，没有读取真实用户令牌。
- 模型和 effort 切换使用真实目录能力及原生字段；managed-session 测试确认切换、自动/手动压缩、关闭恢复后，历史和工具调用配对保持有效。
- 七个真实 POSIX PTY 场景覆盖：输入队列和 Esc、权限选择与草稿保留、工作区切换后恢复、PR 草稿、issue 草稿、插件安装启停卸载、项目 Skill 安装使用卸载和恢复。
- 独立子进程验证 JSON/NDJSON、原生错误后的退出状态、计划批准后恢复，以及无凭据的本地命令。插件诊断 stdout 被隔离到 stderr。
- MCP 使用真实 stdio fixture 完成配置、连接、工具调用、重连和删除；computer-use 验证原生驱动及就绪合约。会话删除回收、恢复和永久清理使用实际 SessionLog 与资源目录。

上述功能的命令与明确范围见 [CLI_GUIDE.md](../CLI_GUIDE.md)、[feature-parity.md](feature-parity.md)、[runtime.md](runtime.md)、[compatibility.md](compatibility.md) 和 [extensions.md](extensions.md)。

## 构建与安装产物

构建不使用 editable 工作树：先导出冻结提交的 Git archive，再构建两个归档，并把 wheel 安装到全新虚拟环境。

| 产物 | 字节数 | SHA-256 | 归档成员 |
| --- | ---: | --- | ---: |
| `box_agent-1.0.7-py3-none-any.whl` | 125,138,504 | `2fcd1c57dae96dc2da934f86d6c90a382f1caa8f32b30367ba7456dbc0bfc67f` | 1,348 |
| `box_agent-1.0.7.tar.gz` | 126,288,432 | `b977f1b63220b8fd81ce0a7ed1f17fcded48bad8f5cdf1585756a2b30bdb3b55` | 2,163 |

两个归档的全部 1,009 个原生 Skill 文件、11 个新增 Python 模块逐字节匹配冻结源码；安装后的新增模块也匹配。归档中没有虚拟环境、Git 目录、Python 缓存或 `.pyc`。

六项安装探针均从仓库外空工作区启动，清除 `PYTHONPATH`；隔离导入确认使用新环境的 `site-packages`。命令包括 `--help`、`agents list`、`settings show`、无凭据的 `sessions list`，以及真实 localhost HTTP/SSE 的 `-p` JSON 请求。

HTTP 探针使用原生显式配置的 private-hosted 路由和合成鉴权，由 `BOX_AGENT_LOCAL_GATEWAY_ORIGIN` 指向本地服务器。验证路径 `/api/web/llm/v2/chat/completions`，字段 `max_tokens`、`messages`、`model`、`stream`、`stream_options`、`tools`，以及原生 `x-client-name: raccoon`、Bearer、组织、platform、session 和 turn header。返回 JSON 为 `completed`、`exit_code: 0`，stdout 无 ANSI 字节。

## 开发冻结版本的验证边界

已达到：冻结源码、源码测试、wheel/sdist 构建、全新环境安装、仓库外导入、新启动 CLI 的真实 HTTP/SSE 与 POSIX PTY 验证。

尚未通过本地验收证明：真实 Office 账号刷新及付费模型请求、Windows/macOS 原生终端、实体桌面 computer-use、已安装 Office 宿主重启、原生可执行运行时打包。Windows/macOS 测试由新增 CI 执行；其他实际设备和账号边界保留在交付说明中，不把 fixture 或源码测试称为真实账号/实体桌面验证。

## 首轮修复验收

首轮完整报告已发布为 [`b459d4de64233df857a926fbb50535922d2cbf0f`](https://github.com/CareyChi/Box-Agent/commit/b459d4de64233df857a926fbb50535922d2cbf0f)，对应本地 `f925852349d39c4c6e38a0220b4e42ae969e028e`、tree `2694cba4df7859ff7de7a594c91d689c850ab00b`。修复在该报告推送后开始，原报告记录的 16 项问题和修复前失败结果保持不变。各项行为与证据对应见 [first-review-fixes.md](../review/first-review-fixes.md)。

### 修复分区与集成状态

本轮修复源码冻结为 `f2cb7d3d680c7fa4aab12d7be1078c21bf3a7ce0`，完整 tree 为 `2971913c58149fc3ae90c1c67a6e39329c67b091`，产品目录 `box_agent` tree 为 `264102ba1dce20467b764ce2b4ce3dcc93c86fe7`。终端提交 `47dc319b06199e51913266ce86753caf1622369e` 已集成；下述安装从此冻结源码导出，不使用可变工作树。

| 检查 | 结果 | 对象与边界 |
| --- | --- | --- |
| 兼容、模型、MCP/CUA 与相关原生回归 | **643 passed，34.37 秒** | 已集成 `829b9ff`、`a489877` 及相关修复；本地协议与真实 stdio fixture，不是实机桌面 |
| 运行时、原生 ACP 与相关回归 | **255 passed，45.45 秒** | 生命周期、Skill 恢复和动态工具修复分区 |
| 最新动态工具曝光回归 | **59 passed，5.57 秒** | `908976b`，包括 v2 已冻结目标在能力变化后的重建 |
| 无 Agent profile 的兼容路径 | **3 passed，0.97 秒** | 原路径不因动态工具同步增加 profile 要求 |
| 终端九模块完整收尾运行 | **256 passed，158.16 秒** | 末次 null-reset 收束前，包含 29 项真实进程/PTY 用例 |
| 最终终端八模块回归 | **227 passed，9.75 秒** | 最终 `47dc319` 的源码、原生状态和命令路径 |
| 最终受影响 null/pending 真实进程 | **7 passed / 23 deselected，30.01 秒** | 末次收束后；其余 23 项沿用未受影响的完整运行证据 |
| 修复后 Python 3.10 集成 | **944 passed / 0 failed / 0 skipped，210.61 秒** | 冻结 `f2cb7d3` 的完整 CI 选择集合，包含全部 30 项真实进程用例 |
| 修复后 Python 3.10 包编译 | **通过** | 集成测试前执行 `python -m compileall -q box_agent` |
| 修复后独立离线 ACP harness | **243 passed / 0 failed / 0 skipped，12.46 秒** | 冻结源码的独立 ACP 测试，不与分区 255 项相加 |
| 修复后冻结源码 wheel/sdist 与独立安装 | **通过** | 新 Git archive、新环境安装、78 个兼容包、16 项真实进程通过 |
| 修复检查点的 GitHub 完整 preflight 与平台矩阵 | **全部成功** | `3f12195` 的运行 `48495661068`，精确结果见后文 |

上述各分区运行覆盖不同集合，不能相加得到一次完整套件的测试总数。终端分区末次只复跑受影响进程选择集；随后冻结源码的 Python 3.10 集成已执行全部 30 项真实进程用例。

### 终端修复命令与末次变更范围

在终端修复工作树运行，`python` 使用已安装锁定依赖的根仓库虚拟环境；显式设置 `PYTHONPATH=.`，确保加载该工作树源码。九模块完整运行命令为：

```bash
PYTHONPATH=. python -m pytest -q \
  tests/test_cli_settings.py tests/test_cli_config.py \
  tests/test_cli_commands.py tests/test_cli_input.py \
  tests/test_cli_runtime.py tests/test_cli_session_trace.py \
  tests/test_cli_output.py tests/test_cli_renderer.py \
  tests/test_cli_experience_process.py
```

最后仅收束显式 `model: null` 的 session-only effort 保留、原子 metadata 和受支持 effort 恢复场景。最终源码重跑上述前八个模块，并对真实进程文件执行：

```bash
PYTHONPATH=. python -m pytest -q tests/test_cli_experience_process.py \
  -k 'null_model or pending_model_reset'
```

两次最终结果分别为表中 227 与 7 项；此前完整运行的 256 项不标作最终源码的又一次完整运行。验证使用本地 HTTP、真实子进程/PTY 与原生会话，没有真实账号或该版本的 Windows 实机结果。

### 冻结源码的集成与 ACP 命令

Python 3.10 使用独立锁定环境，先执行 `python -m compileall -q box_agent`，再完整运行前文“最低 Python 版本命令”的相同文件集合，得到 **944 passed**。本次增加 scratch `--junitxml` 输出保存验收结果，没有改变选择集合或跳过测试；全部 30 项 `test_cli_experience_process.py` 用例包含在内。

独立 ACP 使用锁定验证环境，命令沿用：

```bash
PYTHONPATH=.:test_workspace/acp_eval/src python -m pytest \
  test_workspace/acp_eval/tests -q --tb=short \
  -n auto --maxprocesses=2 --dist=load
```

同样仅额外将 JUnit 写入 scratch，结果 **243 passed**。两次运行均基于冻结 `f2cb7d3`；文档提交不改变产品目录。完整全仓原生 preflight 已由发布后的修复检查点触发，实际结果单独记录在后文。

### 修复后的冻结构建与独立安装

从 `f2cb7d3` 导出 Git archive，在导出的源码构建 wheel 和 sdist，安装到全新非 editable Python 3.12.16 环境。仓库外检查确认导入来自该环境的 `site-packages`；依赖检查为 **78 个包全部兼容**。

| 产物 | 字节数 | SHA-256 | 归档成员 |
| --- | ---: | --- | ---: |
| `box_agent-1.0.7-py3-none-any.whl` | 125,141,919 | `4cf21389505ae4d74d5da4d6ce500880d75d5e3e9a9a52488cce56d1e62a2673` | 1,348 |
| `box_agent-1.0.7.tar.gz` | 126,304,142 | `323787094848b6559c79ea1c2452ad2fe8da1c7968b486bfece3c4bd0124c79d` | 2,163 |

两个产物各自的 1,009 个 Skill 文件和 11 个新增模块与冻结源码匹配，安装后的 11 个模块也逐字节匹配。五个 entrypoint、五个固定 identity/prompt 文件保留原版值，包版本仍为 `1.0.7`。归档没有虚拟环境、Git 数据或 Python 缓存。

**16 项仓库外真实进程检查全部 exit 0**，覆盖导入、帮助、Agent/设置/会话命令、指定配置的 get/set/reget、两次真实 headless JSON 任务，以及删除、回收状态、purge、复用 ID 的存在与导出检查。其中新增的两条修复验证为：

- 显式配置隔离：默认 YAML、`terminal-config.yaml` 和指定配置同时存在；get 读取指定值，set 仅改变指定文件，其他两份文件 hash 不变。
- purge 后复用 ID：以固定 ID 执行首轮任务，delete/purge 后以同一 ID 执行新任务；第二次 provider 请求和导出均没有旧用户/助手历史，新任务内容同时存在于新请求和导出中。会话管理阶段不发模型请求。

总计只有 **2 次 localhost 模拟 provider 请求**，对应两次真实 CLI 任务；管理命令为 **0 次**。HTTP/SSE 使用合成鉴权，保留 `/api/web/llm/v2/chat/completions`、原生六个请求字段和 `x-client-name: raccoon` 等请求头，JSON stdout 保持可解析。此结果证明新安装进程使用本轮代码，不代表真实账号或外部模型联调。

### 已保留的外部追加提交：独立 CI 证据

远端 `308f2636f6a45983780240937fdfc1e302e10825` 提供 C05–C09 的 CI/fixture 修正，后继 `bdb6320b52015f795333fe2916c2bc8388b72c92` 提供输入交接与 PTY 同步修改；两者均已保留。后继的 [GitHub Actions 运行 48491128510](https://github.com/CareyChi/Box-Agent/actions/runs/48491128510) 五个 job 全部成功：

| Job | 实际结果 |
| --- | --- |
| native-suite | **15,816 passed / 486 skipped，744.08 秒**；独立 ACP **243 passed，11.77 秒** |
| Linux Python 3.12 | **874 passed，100.71 秒** |
| Linux Python 3.10 | **874 passed，121.81 秒** |
| macOS | **874 passed，111.18 秒** |
| Windows | **866 passed / 8 skipped，122.58 秒** |

该运行属于 `bdb6320`，发生在本轮 T/R/C 产品修复及完整 preflight workflow 更新之前。它证明所保留 CI/fixture 修正所在 Head 的实际平台结果，不证明后来的修复 Head 已通过。Windows/macOS 的真实 runner 也不等于真实 Office 登录或实体桌面操作。

### 新检查点门禁与验证边界

`f0ef5ad` 将 native job 改为实际执行原 `general_review/ci/preflight.sh` 的 `teamwork/local-ci`，包含锁定依赖安装、编译、原生和 ACP 测试、构建四阶段。`docs/review/**` 的报告推送也触发精确 Head 检查。最终报告 Head 的结果返回前，不记为门禁通过，也不晋升 `main`。

本轮没有验证真实 Office 账号刷新、付费模型请求、实体 macOS/Windows 桌面控制、已安装 Office 宿主重启或原生可执行分发。修复分区的源码与 fixture 成功、独立 wheel 安装、远端检查和完整复审分别记录，互不替代。

## 第二轮完整审查的冻结对象与门禁

首轮修复及其记录已发布为 [`3f121958a6feef09597637920cdc01a54f894700`](https://github.com/CareyChi/Box-Agent/commit/3f121958a6feef09597637920cdc01a54f894700)，对应本地 `f24613fd518b4f28827a19c292ca72914c9940b6`，完整 tree 为 `0fbd111878e9da07107d2b3f19044ab5cc2dacdf`。产品 tree `264102ba1dce20467b764ce2b4ce3dcc93c86fe7` 与前述构建、安装来源一致。

[GitHub Actions 运行 48495661068](https://github.com/CareyChi/Box-Agent/actions/runs/48495661068) 对应该远端 Head。`teamwork/local-ci` job `148977177552` 实际执行原 `bash general_review/ci/preflight.sh`，安装锁定依赖、Python 编译、原生及 ACP 测试、wheel/sdist 构建四阶段全部成功；这次成功后才启动第二轮完整审查。

| Job | 实际结果 |
| --- | --- |
| `teamwork/local-ci` / `148977177552` | **15,886 passed / 486 skipped / 0 failed，812.66 秒**；独立 ACP **243 passed，12.20 秒**；wheel/sdist 构建成功 |
| Linux Python 3.10 / `148977177359` | **944 passed，158.45 秒** |
| Linux Python 3.12 / `148977177466` | **944 passed，176.80 秒**；wheel/sdist 构建成功 |
| macOS Python 3.12 / `148977177039` | **944 passed，225.97 秒** |
| Windows Python 3.12 / `148977177398` | **925 passed / 19 skipped，182.00 秒** |

Windows 的 19 项跳过为 16 项 POSIX PTY 用例和 3 项依赖 shebang 的 POSIX 可执行 fixture，保留实际原因，不记为 Windows 已执行。原生 486 项 skip 也保留原样。上述结果来自真实 GitHub runner，独立于本地的 944/243 项验收和此前 incoming `bdb6320` 的运行。

### 第二轮审查证据边界

三组审查均已完成原版 `da029d484c86eb83d5af1f55f372170c4fb7df1c` 至本次冻结 Head 的完整相关差异，覆盖全部 58 个变更路径及必要调用上下文，包括保留的外部输入交接和 CI 修正；没有只检查首轮修复 diff。

| 审查分区额外运行 | 实际结果 |
| --- | --- |
| 运行时七组聚焦模块 | **162 passed，9.00 秒**；R1–R3 原触发独立复验通过，另确认 RR1/RR2 |
| 终端五组聚焦模块 | **141 passed，4.27 秒** |
| 终端真实进程/PTY 选择集 | **16 passed / 14 deselected，133.67 秒**；另以独立边界探针确认六项问题 |
| 兼容、鉴权、模型、MCP/CUA、扩展与路径 | **96 passed，19.93 秒，无失败、无 skip**；另完成共目录和注册表写入失败复验 |

各分区通过数不相加冒充一次完整套件。三组源码工作树结束时均干净；原生基线与固定身份字节、完整 provider 序列化对照通过。兼容分区直接核对当前 wheel 的 1,342 个产品文件（含 1,009 个 Skill）全部匹配本轮产品 tree，lock 的 package/version 集合未变。它没有重新构建或安装 wheel，已提供的独立安装证据仍按原来源记录。

本轮完整结论为 **REQUEST_CHANGES：10 项 P2**。原 R1–R3 已关闭；T1/T4 的原触发通过但相关配置与事务契约重新打开；C02 在共目录非 placeholder key 条件下仍复现，不能称首轮 16 项全部关闭。审查没有修改产品修复这些问题。

门禁成功证明其确定性步骤通过，不能代替新边界的行为审查；完整问题、首轮关闭映射与复现见 [second-review.md](../review/second-review.md)。本轮源码在报告推送前保持冻结，没有边审边修。审查新增探针均使用离线模型、合成凭据或本地协议 fixture，没有真实账号、付费模型、实体桌面或 Office 宿主重启验证。

## 第二轮修复验收

第二轮完整报告先发布为 [`8e4992c99332a43e2d6a8f1c8758e345745598dd`](https://github.com/CareyChi/Box-Agent/commit/8e4992c99332a43e2d6a8f1c8758e345745598dd)，对应本地 `47329b6b0262669437fdbbce71253402868083ca`、完整 tree `26a5a091a112fd624ee39edbe8c9633acbb4b156`，之后才开始本批修复。[运行 48500569700](https://github.com/CareyChi/Box-Agent/actions/runs/48500569700) 的实际 `teamwork/local-ci` 与 Linux 3.10/3.12、Windows、macOS 四个终端 job 全部成功；这些是报告 Head 的结果，不是第二批修复的远端结果。

### 源码冻结与分区结果

| 对象 | 固定值 |
| --- | --- |
| 第二批完整修复源码 | `2f78449b1136b3289c9ffebbfcc63e0ba40173eb` |
| 源码完整 tree | `70cfec4ded78a71addf5762263bc26d6f138b236` |
| 产品目录 `box_agent` tree | `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f` |
| 共享运行时恢复/权限接口 | `19cca6027b26836d18b14628351607559d6b0505` |
| RR1/RR2 compaction 修复 | `519f0a64d599b8243fae6bddc8351536897c85bc` |
| 模型完整候选/共享 Office | `f6875a6abefe009fc5ae8fb78d46e00edd060c3b` |
| 插件持久化 | `89ceedfc978fd450977456b702dd698a5d475c34` |
| 终端完整接入 | `dbb762992da239296632935b6964889a27714753`，根树集成为 `2f78449` |

| 检查 | 已完成结果 | 证明范围 |
| --- | --- | --- |
| 终端九模块完整运行 | **280 passed / 0 failed / 0 skipped，239.47 秒** | 49 个真实 HTTP/PTY 进程用例，包含 TR2-01–TR2-06 |
| 运行时针对性组合 | **128 passed** | 策略恢复、压缩、预算及共享端口 |
| 追加连续回合回归 | **1 passed** | 20 回合、无收益提前尝试不反复阻塞合法任务 |
| 相关原生契约组合 | **276 passed** | compaction、plan、replay、SDK/ACP、固定 prefix、behavior |
| 模型/鉴权兼容 | **164 passed** | 真实候选绑定、native profile/reasoning、共享 Office、固定身份 |
| 扩展与原生插件组合 | **141 passed** | 五种保存失败、真实进程、PluginRuntime/Host/context 和 Skill composition |
| 冻结源码 Python 3.10 与编译 | **997 passed / 0 failed / 0 skipped，306.27 秒**；编译通过 | 新源码的完整终端/服务/原生兼容选择集合 |
| 独立 ACP | **243 passed / 0 failed / 0 skipped，12.53 秒** | 同一冻结源码的离线 ACP harness |
| 冻结 wheel/sdist、独立安装和仓库外探针 | **通过** | 新 Git archive、新环境、78 个兼容包、16 个进程全部 exit 0 |

分区命令都显式令 `PYTHONPATH` 指向各自独占工作树；没有在另一工作树测试一份未集成的源码。各次选择集合可能重叠，不相加作为一次全库运行。终端完整批次的 23 条既有 forkpty DeprecationWarning 不影响结果；本地 POSIX PTY 成功不等于 Windows 已执行同一分支。

终端命令沿用前文九模块完整运行的文件集合，在 `dbb7629` 上一次完成，包括全部 49 项 `test_cli_experience_process.py` 进程用例。运行时与兼容分区的实现和逐项证据详见 [second-review-fixes.md](../review/second-review-fixes.md)。原 `.25`/`.85` 大输入探针分别完成一次主任务、零次摘要；manual/auto fallback 的当前与关闭恢复请求均保留 Agent/deep。

C2-01 的修复证明使用原生允许的 `level_1 + level_5` 声明，分别对冻结 `3f12195` 和修复树运行同一探针。旧原始 fixture 的 singleton `level_5` 会被既有 normalization 剥除，未通过修改原生规则或旧报告来掩盖。合法对照显示 context 128,000→32,000、有效预算 40,000→19,200、实际 HTTP effort level_1→level_5，用户 40,000 偏好和源文件/原 key/其他 provider 均保留。

插件真实 PTY 在错误返回后、发送新任务前核对历史与注册表字节不变；后续两轮任务正常追加日志并执行原 Tool/Hook。解除落盘错误后的成功 disable 重开相同 Session ID，disposer 恰执行一次，后续模型请求不再提供插件工具。这里没有把后续新日志追加误记为失败当刻的状态变化。

### 第二批冻结构建与独立安装

构建使用冻结 `2f78449` 的 Git archive，独立安装到全新非 editable Python 3.12.16 环境；导入位置在该环境的 `site-packages`。78 个已安装包全部通过依赖检查。

| 产物 | 字节数 | SHA-256 | 归档成员 |
| --- | ---: | --- | ---: |
| `box_agent-1.0.7-py3-none-any.whl` | 125,145,171 | `87ff7d14fa3bf3211387e57ac8e6e9338e1efb54454cfed210c65ed3ff450771` | 1,348 |
| `box_agent-1.0.7.tar.gz` | 126,317,617 | `4a7106eed8496ca1c16fadf4ca6285c31f3411c1b141dd1b270e454735ac6328` | 2,164 |

全部 **1,342 个 tracked `box_agent` 文件**在 Git blob、archive snapshot、wheel、sdist 与新安装目录的内容和路径集合相同，包括 1,009 个 Skill 文件与所有 466 个 Python 文件。目录对照只忽略安装生成的 `__pycache__`/`*.pyc`，没有只抽取新增模块来代替这次修改过的原生 kernel/CLI 文件。逐文件清单 SHA-256 为 `78c4fb8ea100b57afb8380dbbe88ff4c635c97b23891bde3a2af3737943c9334`。五个固定 identity/prompt 文件、五个 entrypoint 与 `1.0.7` 版本保持原版值。

**16 项仓库外真实进程探针全部 exit 0**，验证导入、帮助、默认 hybrid 和四个内置 Agent、Office 默认模板、设置/会话管理、显式配置 get/set/reget、两次真实 headless JSON 任务、删除/purge/同 ID 新建和导出。指定配置以外的默认/terminal YAML 字节不变；purge 后第二次请求与新导出不含旧用户/助手历史。

仅两次任务产生 **2 次 loopback 原生 HTTP/SSE 请求**，管理命令为 **0 次**。请求保留原生 body keys 和 headers，stdout JSON 通过解析。源码、构建、非 editable 安装和新进程验收均已完成；这是 Python wheel 验收，不是原生可执行 runtime 分发、Office 宿主重启、Windows/macOS 实机终端或物理 CUA 验证。

### 本批冻结集成与后续门禁

在冻结 `2f78449` 上，Python 3.10 先执行 `python -m compileall -q box_agent`，随后运行前文“最低 Python 版本命令”的同一文件选择集合，取得 **997 passed / 0 failed / 0 skipped，306.27 秒**。新增 `test_terminal_extensions_process.py` 由 `tests/test_terminal_*.py` 选择，完整 CLI 进程文件也包含在内；stdout 和 JUnit 分别记录结果，未因打包验收成功而跳过源码集成。

随后在相同冻结源码、独立锁定验证环境执行前文 ACP 命令，追加 JUnit 输出至临时验收目录，得到 **243 passed / 0 failed / 0 skipped，12.53 秒**，命令 exit 0。这次 243 项来自本批实际运行，独立于首批相同数量的结果；两次本地集成期间源码和依赖环境保持固定。

本批完整本地验收通过后，整个修复检查点已提交推送。第三轮完整审查在确认该远端 Head 的真实完整门禁成功之后进行，准确结果见下节。物理桌面、真实 Office 账号/刷新、付费模型及已安装 Office 宿主重启仍未验证。

## 第三轮完整审查的冻结对象与门禁

第二批修复及其记录已发布为 [`c4c9d0e0eb7d4231d5496b97ed083faf41029718`](https://github.com/CareyChi/Box-Agent/commit/c4c9d0e0eb7d4231d5496b97ed083faf41029718)，对应本地 `81a6573d50ee64dadcceac8b4e9be1f59f6eacc4`，完整 tree `84deff51c4bba245e2354542bcb0367714fc2d7c`。其产品 tree `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f` 与冻结 `2f78449` 及前述独立安装来源相同。

[运行 48504874980](https://github.com/CareyChi/Box-Agent/actions/runs/48504874980) 对应这个准确 Head。`teamwork/local-ci` job `149008100723` 执行原 `general_review/ci/preflight.sh`，G1.1 锁定依赖安装、G1.2 编译、G1.3 原生与独立 ACP 测试、G1.4 wheel/sdist 构建全部成功。主会话确认该门禁和四个终端 job 的实际结果后，才分派第三轮完整审查，没有把旧 SHA 的 success 复用为本轮结论。

| Job | 实际结果 |
| --- | --- |
| `teamwork/local-ci` / `149008100723` | **15,939 passed / 486 skipped / 0 failed，868.32 秒**；独立 ACP **243 passed，12.19 秒**；安装、编译和 wheel/sdist 构建全部成功 |
| Linux Python 3.10 / `149008100801` | **997 passed，213.08 秒** |
| Linux Python 3.12 / `149008100894` | **997 passed，174.60 秒**；wheel/sdist 构建成功 |
| macOS Python 3.12 / `149008100284` | **995 passed / 2 skipped，285.76 秒** |
| Windows Python 3.12 / `149008100771` | **970 passed / 27 skipped，168.63 秒** |

macOS 的两项跳过要求 REPL sandbox 不可用，但该 runner 的真实 sandbox 可用，因此拒绝场景不适用。Windows 的 27 项跳过是 24 项 POSIX PTY 和 3 项 shebang 可执行 fixture；不是 Windows 已执行这些交互验证。原生 486 项 skip 仍按实际结果保留。以上均来自真实 job，未伪造 status，也未在审查时重复运行整套 preflight。

### 第三轮完整审查与独立复验

三组完整审阅均已结束，范围为原版 `da029d4` 至准确 `c4c9d0e` 的完整差异，共 **64 个唯一分配路径**：运行时 19、终端 15、兼容/扩展/交付 30；实际 diff 为 23 产品、19 测试、16 文档、2 README 和 4 个配置/依赖文件。范围清单与 Git 差异集合完全相同，没有只读最新修复。

| 本轮 reviewer 实际运行 | 结果 |
| --- | --- |
| 运行时、会话与身份八模块 | **196 passed，11.92 秒** |
| 原生 compaction/commit/replay/plan/budget/retention 七模块 | **83 passed，5.05 秒** |
| CLI 九模块，含全部 49 个 HTTP/PTY 进程用例 | **280 passed / 0 failed / 0 skipped，306.12 秒** |
| 鉴权、模型、MCP、扩展、扩展进程、身份和路径七模块 | **109 passed / 0 failed / 0 skipped，24.08 秒** |
| 新插件清理失败 PTY probe | **2 passed，9.10 秒**；这两项证明故障复现，不是业务验收通过 |

测试均显式引用冻结审查树，依赖环境未同步改装。各集合可能重叠，不相加作为全库结果。原生完整 suite 和 ACP 的远端结果来自前表，本地 reviewer 没有重复运行整套 preflight、重新构建或安装 wheel。

运行时 R1–R3、RR1–RR2，终端 TR2-01–TR2-06 与首轮 T1–T4，以及兼容 C01–C09、C2-01/C2-02 的原触发均独立复验关闭。当前策略多次切换→正常 summary→fallback→物理关闭重开的新组合也通过；固定 identity/system、原日志前缀和工具配对保持。合法 shared catalog probe 使用原生允许的 level_1+level_5，源文件/原 key/provider 不变。

本轮仍确认 **5 项新的 P2，结论 REQUEST_CHANGES**：失败的 headless 启动持久化新 Agent、Hook 保存拒绝后仍生效、Hook reload 移除启用插件贡献、Skill 卸载保存失败损坏安装管理状态，以及插件提交后清理错误使 session 无法自动重开。它们与旧触发分别列出，完整最小位置、输入、状态与证据见 [third-review.md](../review/third-review.md)。不存在以原触发关闭代替新边界验收的结论。

探针自身调整也按来源记录。运行时初次误将 v1 要求为 v2 catalog，又把正常 session/end-seed 追加误判为日志不应变化；纠正本轮断言后单独重跑，原失败日志保留。终端旧脚本对 requests[-1] 的残留输出不作为新请求证据，改以实际前后计数确认零请求。产品及旧审查文件均未为 probe 改动。YAML Hook 失败来自实际临时路径目录错误；两个扩展失败来自精确 write_json/rmtree 边界注入，没有声称制造真实磁盘故障或 Windows 文件锁。

五个固定身份/提示文件对照通过。兼容审查重新确认 Reviewed Head 与 `2f78449` 的产品 tree 相同，并读取前述完整 1,342 文件、16 安装进程及产物 hash 回执；这属于独立核对已有安装证据，不是重新执行安装。离线成本 benchmark 再测与已记录口径一致，仍不代表真实账单或缓存命中率。

完整报告先提交推送，随后才分派第三批修复；报告产生的新 Head 需运行自身门禁，最终 main 晋升仍待最后报告 Head 的真实检查成功。本轮使用离线模型、合成凭据、本地协议与 Linux PTY，没有真实 Office 登录/刷新、付费模型、实体桌面或 Office 宿主重启证据。

## 第三轮修复验收

第三轮完整报告已发布为 [`6b210f03c5ee70a62841e3ac87d2409f44e81d2a`](https://github.com/CareyChi/Box-Agent/commit/6b210f03c5ee70a62841e3ac87d2409f44e81d2a)，本地对应 `79b626fc2a07e184f8ee078c6d53c93399792543`，完整 tree 为 `24e7330a0cad71b106a438373d3f7f1388cffab0`，产品 tree 仍是 `ab1731d777bffbb0ef76cbb9eb9fcc05aadd890f`。本批修复在这个完整报告推送后开始。

报告 Head 的 [运行 48510130644](https://github.com/CareyChi/Box-Agent/actions/runs/48510130644) 已结束，整体 **failure**：Linux 3.10 job 在安装 rg 阶段失败、测试未执行，native 与其他三个终端 job 成功，详见后文 CI3-01。它与被审 `c4c9d0e` 的成功运行 `48504874980` 是两个检查点，两者都不能证明本批新修改。

本批终端、扩展与 CI 已统一冻结为 `6dc95e1f29de48157ad7d58e3377fc9cea73455a`，完整 tree `49094b95054d52f0b7f406947e14501f7f53a1bf`，产品 tree `7ffa15a562b053d20b68ed7374ae84dd97e84c80`。Python 3.10 编译、定向整合、新构建与独立安装均已通过。验收按 [third-review-fixes.md](../review/third-review-fixes.md) 的五项映射核对失败阶段和后续实际行为，不把保存后的清理故障回退为“未提交”，也不以 YAML/registry 未变替代实际 Tool/Hook 或会话继续执行的证明。

本批本地不重复完整 native/ACP；分区验证和本次交叉边界整合分别计数，推送后准确 Head 的原生完整 preflight 仍必须实际执行 native 与 ACP，成功后才进行第四轮审查。

### 已交付分区证据

终端提交为 `a2a46d0e3071086ccc72fb4275092ceacf61a290`，根树集成为 `80e2e1a7c4cea241b74662958d7b3807e383ad9b`。完整九模块回归 **293 passed / 0 failed / 0 skipped，278.23 秒**，包含 56 个真实 HTTP/PTY 用例，报告 25 个 forkpty DeprecationWarning。

未知 revision、非法 effort、实际原生 REPL 沙箱拒绝和本地 API 401 四种启动失败均保持此前有效 messages 与 metadata，无新 CLI 策略写入，旧 events 前缀保留；普通恢复仍使用原 Agent。前三种零 HTTP，401 仅执行 API 验证。正常原生生命周期追加保留，任务已经开始后的失败不撤销策略和记录，显式 default-agent 保存仍独立成立。

实际 YAML 临时路径目录错误使 Hook add 保存失败后，config/Agent/resources 保持原引用，后续原生 read_file 不带未保存变换，reload 写入失败也不改变原模块行为。空 YAML reload→add→模块源更新 reload→remove→resume 的六轮工具输出持续包含插件 Hook，配置 Hook 变化与源一致；六个原生实例各关闭一次，registry 字节及旧历史保持。忙时事件闸确认 Hook 变更排队至回合结束后保存和重开。

扩展分区提交为 `5a93672eb05673a01a24370666ff2ef4f22b0d12`，根树集成为 `6d539ba7c1534152670bdabe448daff5af2f32a3`。六模块组合（terminal extensions、真实扩展进程、PluginRuntime lifecycle、PluginHost、Host context、Skill composition）为 **152 passed，3 warnings，20.33 秒**。早期两个 owned 文件的 31 项检查包含在该组合中，不累加。

user/project Skill 保存拒绝后，原 registry、安装文件、活动引用和历史保持；解除故障后正常重试成功，重装只有一条登记，再卸载为零条。原缺失副本/重复记录的恢复只影响当前 scope/name/workspace，提交后隔离副本的清理残留在原生扫描根外。

插件 update/uninstall 的提交后清理故障各有 native 和真实 PTY 验证，receipt 保留 committed 与重开字段，并明确返回 cleanup_errors。CLI 同 ID 重开后两轮任务分别新增 3/2 次 HTTP；update 的实际 v2 Tool/Hook 生效，uninstall 后工具撤销。旧实例 disposer 一次，update 的新实例最终退出另一次；原 source 字节与 journal 前缀保持，后续历史正常追加。原触发的三份修复期望 probe 另运行 exit 0，旧审查文件未改。

本节各作者组合分别记录，不相加为统一源码或全库计数；统一测试和本批构建安装分别记录，不沿用旧批次的包或 CI 成功。

### CI3-01：报告检查点的依赖安装失败

`6b210f0` / run `48510130644` / Linux 3.10 job `149025968548` 在安装 ripgrep 阶段 exit 100，错误为 `E: Unable to locate package ripgrep`；测试步骤没有执行。原始日志显示镜像 Ubuntu 26.04，本次 apt update 只列 Microsoft feed。这是实际观察，未据此推断全平台原因。

该交付验收事件在第三轮完整报告发布后发生，由独立 CI owner 修复安装路径，不回写旧报告，也不将源代码 finding 数从五改成六。全部五个 job 的最终结果如下，均属于旧报告 Head `6b210f0`，不代表本批修复。

| 报告 Head 的 job | 实际结果 |
| --- | --- |
| `teamwork/local-ci`，`149025968049` | **success**；native 15,939 passed / 486 skipped / 0 failed，881.21 秒；ACP 243 passed，12.14 秒；准确 checkout、G1.1–G1.4 与 wheel/sdist 构建成功 |
| Linux Python 3.10，`149025968548` | **failure**；apt 安装 rg exit 100；pytest 未开始，后续验证步骤 skipped |
| Linux Python 3.12，`149025968529` | **success**；997 passed，194.88 秒，分发包构建成功 |
| macOS Python 3.12，`149025968776` | **success**；995 passed / 2 skipped，316.74 秒 |
| Windows Python 3.12，`149025968821` | **success**；970 passed / 27 skipped，196.80 秒 |

macOS 两项要求不可用 REPL 沙箱的拒绝 fixture 因本机条件不符而跳过；Windows 跳过 24 个 POSIX PTY 和 3 个 shebang fixture。原失败 job 未重跑覆盖，已有结果与新修复 Head 的后续运行分别留证。

CI 修复提交为 `ea48d83c04a77378235d017553e9f0364f44ba54`，根树集成为本批冻结 `6dc95e1f29de48157ad7d58e3377fc9cea73455a`。官方 ripgrep 15.1.0 Linux x86_64-musl 固定包沿用前次成功 runner 实际版本，digest 与官方发布元数据一致。终端 Linux、native preflight 和 main 矩阵使用同一 CI-only 下载/校验入口；隔离 RUNNER_TEMP 的实际下载、校验、安装和 `rg --version` 均成功，PCRE2 可用，共享环境未改。

Python 3.10.22 将该 binary 加入 PATH 并设置 `BOX_AGENT_TEST_REQUIRE_RG=1`，真实搜索模块 **108 passed / 0 skipped，8.66 秒**，原 preflight 契约模块 **12 passed，1.30 秒**。YAML 结构核对确认除三个安装 run 外字段一致，bash 语法和 diff 检查通过，原 preflight/test 脚本未改。这些是 CI 依赖修复的本地实证，后续统一源码与远端完整门禁仍须分别记录，详见 [third-review-fixes.md](../review/third-review-fixes.md) 与 D31。

### 本批冻结源码的定向整合

主会话在冻结仓库根目录使用 Python 3.10，先执行 `PYTHONPATH=. python -m compileall -q box_agent`，成功后执行定向 pytest。完整命令 exit 0，结果为 **197 passed / 0 failed / 0 skipped，70.10 秒**；JUnit 197 tests、0 errors/failures/skips，time 70.090。

选择包含完整 CLI commands/config、terminal extensions 和扩展进程、模型、Agent profile、原生身份兼容七模块，以及启动拒绝、已开始任务失败、Hook 保存拒绝和 Hook 重载组合四个 test node 的七个真实进程用例。完整命令见 [third-review-fixes.md](../review/third-review-fixes.md)。该运行覆盖本批交叉风险，与上述作者分区测试有重叠，不相加为一次全库结果。

### 本批冻结源码的构建与独立安装

本批直接从 `6dc95e1f29de48157ad7d58e3377fc9cea73455a` 的 Git archive 构建，没有复用前一批产物。新建非 editable Python 3.12.16 环境安装 wheel，78 个依赖通过兼容性检查；仓库外 16 个真实 CLI 进程探针全部 exit 0。本次构建、安装和探针均一次通过，没有失败或重跑。

| 新产物 | 字节 | 成员数 | SHA-256 |
| --- | ---: | ---: | --- |
| `box_agent-1.0.7-py3-none-any.whl` | 125,145,476 | 1,348 | `485a1aa4dbcef3df5d44b9059501ee25e952c545b3df06764e72845cd41396a0` |
| `box_agent-1.0.7.tar.gz` | 126,323,922 | 2,164 | `20c1a3d40587a8793761a2af54c114d868aa9e2c0c3d75b1eeed09b982241027` |

全部 1,342 个 tracked `box_agent` 文件（1,009 个 bundled Skill 文件、466 个 Python 文件，共 208,812,913 字节）在 Git blob、archive snapshot、wheel、sdist 和安装目录的路径集合及内容一致；只排除安装生成的 `__pycache__`/`.pyc`。分发包没有 Git、虚拟环境或 bytecode 杂项。

清单记录按 `json.dumps(records, sort_keys=True, separators=(",", ":"))` UTF-8、无末尾换行计算的 canonical SHA-256 为 `85fedb188a975da48ae3b35e86f81ad63d7334ca6a201dc4eaeaee8462b9c541`；落盘格式化 `all-package-files-manifest.json` 的文件 SHA-256 为 `fe6c892726e3363e1c91ef3b8727c4398867773b1ec7f3537df0baed8782d75a`。两者口径不同，均已复算。

进程验收包括 import/help、四个 Agent、默认 hybrid、settings/sessions、显式 config 的读写隔离、两轮无头 JSON 任务与 delete/purge 后相同 ID 的新历史。两次原生 loopback HTTP/SSE 请求的 body/headers 与固定身份断言通过，管理阶段零 provider 请求；清理后第二次请求和导出均没有旧历史。Office 默认模板、五份原身份/提示文件、五个 entry points 与版本 1.0.7 保持。

证据为本批 `acceptance.json`、`all-package-files.json`、清单与 `case-private/result.json` 的独立安装回执。这里验证 Python wheel/sdist，不包含 native executable runtime 构建、真实 Office 账户/付费 API、Windows/macOS 原生终端、Office 宿主重启或物理 CUA。

## 第四轮完整审查与精确 Head 验收

本轮 Reviewed Head 为 [`5d260c9b9d453919ebd0e7fc88e55882aae5fc37`](https://github.com/CareyChi/Box-Agent/commit/5d260c9b9d453919ebd0e7fc88e55882aae5fc37)，本地等树提交为 `102e6bac1853b440d34df503ff3a377e3c5c4b8f`；base 仍为 `da029d484c86eb83d5af1f55f372170c4fb7df1c`。完整 tree 为 `a29a8f531ab2cfeb5fa964157cbee86d39ed9005`，产品 tree 为 `7ffa15a562b053d20b68ed7374ae84dd97e84c80`。

第三修复先发布为 `6b4582c942a5068c98e5894447e813b44acba845`，随后异步发布交接产生同树空提交 `dd1ea05fca0903624942ae9168d6d64d6cc55cab`；两者完整 tree 都是 `e9135e0d27eb4917cc1610fabb4bbca6a73e2a31`，与本地 `2f5a42796c60f6239b085b0cf30a7dd77601fb9f` 相同。产品没有重复修改，历史没有强推或覆盖。空提交不匹配 workflow 路径过滤，因此不能沿用父提交检查。随后新增的 [发布回执](../review/third-repair-publication.md) 形成 `5d260c9`，它自己的完整检查实际成功后才开始本轮审查。

### 准确提交的远端完整门禁

主会话独立核验 [运行 48514668050](https://github.com/CareyChi/Box-Agent/actions/runs/48514668050) 的五个 job 均为 success；兼容分区另读五份原始日志，核对 checkout、安装过程和最终结果。此处只记录 `5d260c9`，不借用 `6b4582c` 的辅助运行，也不改写旧第三报告 Head 的 CI3-01 失败。

| Job | 本轮准确 Head 的实际结果 |
| --- | --- |
| `teamwork/local-ci`，`149041507069` | **15,963 native passed / 486 skipped / 0 failed，928.13 秒**；随后 **243 ACP passed / 0 failed，12.32 秒**；G1.1 锁定安装、G1.2 编译、G1.3 native/ACP 和 G1.4 wheel/sdist 均成功 |
| Linux Python 3.10，`149041508035` | **1,021 passed / 0 failed / 0 skipped，250.73 秒** |
| Linux Python 3.12，`149041507788` | **1,021 passed / 0 failed / 0 skipped，293.69 秒**；分发包构建成功 |
| macOS Python 3.12，`149041508030` | **1,018 passed / 0 failed / 3 skipped，345.47 秒** |
| Windows Python 3.12，`149041507887` | **990 passed / 0 failed / 31 skipped，244.87 秒** |

macOS 三个拒绝 fixture 要求 REPL sandbox 不可用，该 runner 条件不符；Windows 跳过 28 个 POSIX PTY 和三个 shebang fixture。原生 486 个条件跳过保留于日志。Windows/macOS 的这些结果不能转换为已实际操作 Windows PTY 或物理桌面的结论。

CI3-01 的修复在本 Head 得到实际验证：Linux 3.10、Linux 3.12 和 native 三个 job 均使用已校验的 rg 15.1.0，完整测试确实执行。结构化比较另确认两个 workflow 只替换三个安装 run；原 preflight/test 脚本、native/ACP、平台矩阵、真实搜索断言和构建步骤保持，不把这五个 job 称为额外运行了 main workflow。

### 同产品树安装证据核对

本轮没有重新构建、安装或重跑上述 16 个 installed-package 进程。兼容 reviewer 确认本 Head 与冻结安装源 `6dc95e1f29de48157ad7d58e3377fc9cea73455a` 的 `box_agent` tree，以及 pyproject、lock、README、MANIFEST 构建输入 blob 相同；再将本 Head 全部 **1,342 个产品文件**的路径、长度和 SHA-256 对照既有清单，全部匹配。

既有 wheel/sdist 的实物 hash 重新计算后仍分别为 `485a1aa4dbcef3df5d44b9059501ee25e952c545b3df06764e72845cd41396a0` 和 `20c1a3d40587a8793761a2af54c114d868aa9e2c0c3d75b1eeed09b982241027`。canonical 清单仍为 `85fedb188a975da48ae3b35e86f81ad63d7334ca6a201dc4eaeaee8462b9c541`。上述新非 editable 安装、78 包依赖检查、16 进程、两次 loopback HTTP/SSE、管理零请求、版本 1.0.7 和五个 entry points 的原始回执可用于同产品树；本轮源码 probe 不冒充新的安装结果。

### 完整覆盖与本轮独立执行

三分区全部完成，覆盖 base→Head 的 **69 个唯一变化路径**，无缺项和重复分配：runtime 19、terminal 15、compatibility/delivery 35；分类为产品 23、测试 19、文档 19、README 两项、交付配置六项。范围与 Git diff 精确相同，最终分区报告和证据摘要见 [fourth-review.md](../review/fourth-review.md)。所有审查源码保持冻结、干净；本轮没有修复产品，也没有先修改 D4-01 涉及的 runtime.md。

reviewer 使用既有 Python 3.12.16 环境和各自冻结 worktree，显式设置 PYTHONPATH，关闭 bytecode/cacheprovider，不同步或安装依赖。本轮实际源码测试如下，各集合可能重叠，不相加成全库结果。

| 独立检查 | 实际结果 |
| --- | --- |
| Runtime、profile、会话与身份八模块 | **196 passed / 0 failed，15.23 秒** |
| Native compaction/persistence 七模块 | **83 passed / 0 failed，5.03 秒** |
| CLI 九模块 | **293 passed / 0 failed / 0 skipped，389.40 秒**，含 56 个真实 HTTP/PTY 用例 |
| Auth、模型、MCP、扩展、扩展进程、身份与路径七模块 | **120 passed / 0 failed / 0 skipped，42.71 秒** |
| Runtime 原触发和多策略组合 probe | **10 个进程 exit 0，21.819 秒**；实际摘要、fallback 和物理关闭重开保持当前策略 |
| C4 disposer update/uninstall 的 PTY 故障及正常重启恢复 | **同两项 probe 扩充后 2 passed，18.09 秒**；早期同两项的 13.58 秒不另加计数 |
| 插件缺少必需配置的初始化恢复边界 | **1 passed，11.92 秒**；离线 disable 后 resume 成功，不列额外 finding |

运行时两组各有一条关闭 cacheprovider 后遗留 cache_dir 选项 warning；终端 26 条为一条该 warning 与 25 条 forkpty 弃用提示；兼容四条为一条该 warning 与三条 forkpty 提示。记录 probe 成功是指其预期断言成立；故障 probe 的 exit 0 不代表被测功能已正确。

旧 R1–R3、RR1/RR2、T1–T4、TR2-01–TR2-06、T3-01–T3-03、C01–C09、C2-01/C2-02、C3-01/C3-02 的原触发均独立复验关闭。关闭范围以报告逐项证据为准：运行中 MCP 管理、插件 Hook 重载组合和旧目录清理失败仍分别正确，不能代替新入口的验收。

### 当前结论及边界

完整审查结论为 **REQUEST_CHANGES：三项 P2、一项 P3**。四项均保留到报告发布后的统一修复阶段。

| ID | 级别 | 真实失败或文档偏差 |
| --- | --- | --- |
| R4-01 | P2 | 初次 eager MCP 只注册活动工具，未同步 profile 基表；实际首轮调用成功后，切到另一个无工具限制的 Agent，v1 请求工具或 v2 搜索结果消失，服务端仍 connected |
| T4-01 | P2 | Hook 命令成功同 ID 重开时，已确认接收的后续队列和待发附件消失；旧会话历史、策略和插件 Tool/Hook 仍正常 |
| C4-01 | P2 | registry 已提交后 native disposer 抛错，session 留在 closing、writer 仍持有且缺少重开回执；当前终端后续两任务零 HTTP，正常退出再 resume 可恢复 |
| D4-01 | P3 | 当前文档误称 ACP 默认严格恢复；真实普通 Python/ACP 装配为 False/True，源代码从 base 起已如此，不是新增原生运行时故障 |

R4 实证使用真实 native managed loop、后台 loader、FastMCP stdio、工具和日志，adapter 只提供确定性模型调用；它不是新增完整 CLI PTY/HTTP 场景。T4 的三种 Hook 队列场景和 reload 附件场景均为真实 PTY；其他共用重开入口仅记录源码可达影响。C4 的普通 disposer 异常来自合法 fixture，原生 Host 未替换；明确再次 close 能完成原生 bookkeeping 且不重复 dispose，但 SessionLog 仍须由 host 正确释放。实际缺配置的 initializer 失败已有离线 disable/resume 恢复，不扩展成通用插件故障容错要求。

本轮保留 probe 自身初次失败：MCP 探针起初选择了 BOX_AGENT_HOME 允许范围外的 workspace，原生配置按预期拒绝；附件 probe 的旧 12,000 预算无法容纳实际 12,918 历史，原生 hard-limit 按预期拒绝。只修正新 probe 的合法路径/20,000 预算后取证，原脚本与失败日志保留，冻结产品未变。合法 Office catalog probe 继续使用 level_1+level_5，不改写前轮审查原始记录。

五个固定身份/提示文件、原生 LLM serializer 与请求协议、140 条 package/version 集合及既有日志前缀继续核对保持。离线 benchmark 仍是固定四任务合成口径，不推断真实缓存命中或费用。审查没有使用真实 Office 账户/远端刷新、付费 API、生产外部 MCP、物理 CUA、native executable runtime 或用户 Office 宿主重启。

本轮完整报告先提交推送，再开始第四批修复；新的报告 Head 和后续修复 Head 都需各自真实门禁。当前没有第四批修复结果或最终批准结论，main 晋升继续等待最后完整报告 Head 的实际检查成功。

## 第四轮修复验收

第四轮完整报告已发布为 [`eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e`](https://github.com/CareyChi/Box-Agent/commit/eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e)，本地对应 `755bfd1292395eba8f9b1a154aa010271186427e`，完整 tree 为 `fe282585330e6b73cb7d1bf98593dee520053b92`；它的 parent 是已审 `5d260c9`。主会话核验发布后才分派本批四项修复。

第四报告自身的 [运行 48521703400](https://github.com/CareyChi/Box-Agent/actions/runs/48521703400) 已完成，五个 job 全 success：native 15,963 passed / 486 skipped，810.13 秒；ACP 243 passed，11.99 秒；Linux 3.10 为 1,021 passed，240.13 秒；Linux 3.12 为 1,021 passed，311.50 秒并构建成功；macOS 为 1,018 passed / 3 skipped，373.05 秒；Windows 为 990 passed / 31 skipped，198.36 秒。该结果属于 `eebe6fb6` 的旧产品树，不能批准下述本批新修改。原回执为 fourth-report-ci.json 与五份日志，旧完整报告未回写。

D4-01 当前说明已更正：`allow_partial_restore=False` 为严格恢复，`True` 为允许部分恢复。构造默认/普通 Python、原生 ACP、增强终端分别按实际装配说明，revision 继承当前 runtime 的选择。第四轮已记录的真实 host probe 为 Python False、ACP True，两个场景各零 provider 请求；此次仅核对源码与文档，没有改 ACP 行为或重跑探针。完整校正及其余三项映射见 [fourth-review-fixes.md](../review/fourth-review-fixes.md)。

本批统一源已冻结为 `c7c323f78303d7da4b3f83602cc7ab174f135eaa`，完整 tree 为 `c8bddba5da72257989ddd7454b747b268b436737`，产品 tree 为 `538286ae5dd7750863265a8ee699372f387cad86`。Python 3.10 定向整合、新构建及独立安装均已完成，下文分别记录其真实结果，不套用第三批的成功计数、安装 hash 或已审 Head 的 CI。

作者阶段证据已完成。终端提交 `bf3c175a650115cce792d7c231d2fe3db2fb9d3c` 的 Python 3.12.16 三个不重叠选择集分别为 61 passed（37.79 秒）、33 passed（48.41 秒）及 17 passed（83.69 秒），共 111 个不同用例；Python 3.10.22 的五项复验为 4.30 秒，是其中子集。扩展提交 `792eebd6b071f8ef328d00f318c3a0f55af5362d` 的 3.12 服务/进程分别为 40 passed（4.12 秒）与 5 passed（27.62 秒）；3.10 同两模块 45 passed（32.44 秒），不累加。其原 disposer 触发独立正向 PTY 两例为 13.89 秒，证明同进程后续任务完成及正常退出恢复。

终端首次 fixture 对 runtime 消息来源、v2 工具可发现性、hosted 默认与合法 workspace 的前提错误，均在最终选择集运行前修正并保留旧日志；扩展修复前新增回归按原故障失败的日志也保留。完整真实队列/附件/MCP/Tool/Hook、关闭状态与 writer 证据，以及准确执行命令详见本批修复记录；这些源码结果不作为安装包结果。

### 统一源的最低 Python 版本验收

冻结源码使用 Python 3.10.22 编译成功，随后九模块定向整合 **162 passed / 0 failed / 0 skipped，111.50 秒**，完整命令 exit 0。模块覆盖 cli_input、cli_commands、cli_reopen_state、terminal_startup_mcp、terminal_extensions、terminal_extensions_process、terminal_models、agent_profiles_cli 和 terminal_compatibility。准确 cwd、PYTHONPATH、解释器和完整命令记录于 [fourth-review-fixes.md](../review/fourth-review-fixes.md)，原输出为 fourth-repair-python310.log/xml。

这次整合验证同一冻结源的交叉边界，不与各作者重复选择集相加。本批本地未重跑完整 native/ACP；后续推送准确 Head 的完整门禁仍须真实运行。

### 本批新构建及独立安装

包 owner 从相同冻结源新建 Git-archive snapshot、wheel/sdist 和非 editable Python 3.12.16 安装环境。全部步骤首次成功，78 个安装依赖通过兼容性检查，16 个仓库外 CLI 进程 probe 均 exit 0。这里是本批实际新安装，没有复用第三批产物或安装结果。

| 新产物 | 字节 | 成员数 | SHA-256 |
| --- | ---: | ---: | --- |
| `box_agent-1.0.7-py3-none-any.whl` | 125,146,365 | 1,348 | `6005db7950c0b5b6c35ceb8265a7fa465ac4be87a80b0c2fbc6e44e5792a5084` |
| `box_agent-1.0.7.tar.gz` | 126,335,169 | 2,166 | `9b1a268401c6050a03afcd8062fceb3798653595eaefcf20304543e119723bff` |

全部 1,342 个 tracked 产品文件（1,009 个 Skill 文件、466 个 Python 文件、208,816,689 字节）在 Git blobs、archive、wheel、sdist 与安装目录的路径集合和逐字节内容相同，只排除安装生成的 bytecode。canonical 清单 SHA-256 为 `4bc2e542e39cf13528d9cbd508e0d5ac0921b52a877493f7d4f046dba9e62cc4`，按 `json.dumps(records, sort_keys=True, separators=(',', ':')).encode()`、无末尾换行计算；250,335 字节的格式化 JSON 文件实际 SHA-256 为 `cf084b1ad5e49568e085cfa944bc3a255355628183015dff20a3e05aa0e780e0`。摘要对象及序列化口径分开记录。

两个已安装无头任务通过原生 loopback HTTP/SSE，管理阶段零 provider 请求。import/help、四个 Agent、默认 hybrid、Office 模板、settings/sessions、显式 config 隔离、无头 JSON、delete/purge 后同 ID 新历史与导出均通过；五份固定身份/提示、五个 entry points、1.0.7 版本及 native body/headers 保持。复杂队列/MCP/disposer 流程由前文源码真实进程证明，安装层验证同一产品文件与上述 16 个进程，不称已重跑全部源码交互场景。

证据目录为 `package-repair-final-czor2pxr`，包含 acceptance.json/md、all-package-files.json、all-package-files-manifest.json、manifest-hash-details.json 与 case-private/result.json。主会话独立核对 source/build-input hashes、全文件清单与安装结果；文档核对清单两种摘要口径。AGENTS、pyproject、uv.lock、MANIFEST 本批未改，既有历史报告和原始 probes 保留。

本次交付验证到 Python wheel/sdist 的构建、安装和本地原生进程。没有真实 Office 登录或远端刷新、付费 API、Windows/macOS 实机终端、物理 CUA、native executable runtime 构建或 Office 宿主重启证据。整批推送后的准确 Head 完整 native/ACP 门禁与平台矩阵尚待运行，成功后才开始第五轮完整只读审查；四项修复尚未被新一轮独立审查宣布关闭。

## CI4-01：第四批首次门禁与测试环境补正

第四批已发布为 [`42286536056b97351cbfeb923476ec9e3fdc06c1`](https://github.com/CareyChi/Box-Agent/commit/42286536056b97351cbfeb923476ec9e3fdc06c1)，本地对应 `1a9ae2eeada05530e03599c234d4b785e07d93ae`，完整 tree 为 `326822dc2e397da73d65868fae7554526f2bef8c`，产品 tree 为 `538286ae5dd7750863265a8ee699372f387cad86`。[运行 48525246970](https://github.com/CareyChi/Box-Agent/actions/runs/48525246970) attempt 1 的五个 job 已结束，整体 **failure**。

| 准确 Head 的 job | 实际结果 |
| --- | --- |
| `teamwork/local-ci`，`149078152499` | **success**；15,999 native passed / 486 skipped / 0 failed，736.53 秒；243 ACP passed / 0 failed，8.48 秒；锁定安装、编译、完整测试和 wheel/sdist 构建均完成 |
| Linux Python 3.10，`149078152588` | **success**；1,057 passed / 0 failed / 0 skipped，337.83 秒 |
| Linux Python 3.12，`149078152703` | **success**；1,057 passed / 0 failed / 0 skipped，347.13 秒，分发包构建成功 |
| macOS Python 3.12，`149078152428` | **success**；1,054 passed / 0 failed / 3 skipped，330.22 秒 |
| Windows Python 3.12，`149078152465` | **failure**；1,011 passed / 1 failed / 45 skipped，326.38 秒 |

唯一失败为配置隔离测试的 `[False]` 参数，在真实 `doctor --json` 的原 25 秒外层等待处收到 TimeoutExpired。原日志未提供 doctor 内部输出、堆栈、阶段耗时或 npm 记录，不能认定当次 Windows 一定卡在 browser/npm，也不能把其他四个 job 成功写成完整门禁通过。第五轮完整代码审查尚未开始；本项为单独 CI 验收事件，不修改前四轮报告或修复记录。

完整只读诊断在 Linux 通过延迟回环 registry 复现同一失败机制：真实可选 browser 检查内部 npx 有 30 秒预算，外层只有 25 秒。另一次独立 doctor 验证允许内部完成，32.772 秒后 exit 0、API ok、browser warning；其诊断外层 40 秒没有写回产品或原测试。仅给测试 env 副本加 `NPM_CONFIG_OFFLINE=true` 后，原两参数在 8.523/8.755 秒完成全部断言，原 25 秒、真实 CLI/npx 和本地 LLM 保留，45 秒延迟 registry GET 均为零，本地 LLM 各一次正确模型请求。

这些是原测试函数的过程探针，未执行 pytest 的其他 autouse fixtures，不计为新增 CI pytest pass。原共享 fixture 仍提供独立 home、配置和 HTTP；初始 npm cache 为空、PATH 未改，真实 npm 记录 ENOTCACHED 并按原 doctor warning 语义返回。局部清空 PATH 的早期候选未采用。源代码对照、原失败日志摘要和全部诊断证据见 [fourth-repair-ci.md](../review/fourth-repair-ci.md)。

### 实际测试修正与直接验收

作者提交 `b47faa9cd9ccbc7438e097357d1fac6af56a2d1e` 已集成为 `3924778bef40101b58fb9e4438ad338587330f1d`，完整 tree 为 `c43296fcaa20101a8961cbe0033ce03d9c3cc2df`。唯一测试文件两行新增、一行删除：在此测试自己的 env 副本加入 `NPM_CONFIG_OFFLINE=true`，内部 run 使用副本；原 25 秒、全部断言、共享 fixture、产品和 workflow 保持。

原两个参数在 Python 3.12.16 为 **2 passed / 0 failed / 0 skipped，17.08 秒**，Python 3.10.22 为 **2 passed / 0 failed / 0 skipped，17.39 秒**。这是两个唯一用例跨解释器的四条执行记录，不累加为四个独立用例。随后实际修改后测试的两个慢 registry 场景分别 7.539/8.446 秒通过，GET 均为零、本地 LLM 各一次 `wizard-selection` 请求。

验证父环境显式移除大小写两种 offline 变量，新过程探针也不从外层加入 offline。原 fixture env 在测试前后均无该键，PATH 未改、初始 cache 为空，真实 npm 仍执行 dry-run 并记录 ENOTCACHED；这次通过来自实际测试的局部副本。被执行文件 SHA-256 `a6959786dd3726961880debfa7fd448b52075a28b2ce157c9d801407af13350d` 与最终提交一致。完整命令、JUnit、协议观测和对象检查见 `ci-fourth-windows-repair/source-and-validation.json`、handoff.md 及 [fourth-repair-ci.md](../review/fourth-repair-ci.md)。

### 相同产品安装证据复用

主会话确认从 `c7c323f` 到 `3924778` 的 `box_agent`、pyproject、uv.lock、README 和 MANIFEST 无变化，产品 tree 仍为 `538286ae5dd7750863265a8ee699372f387cad86`。因此复用上述 `package-repair-final-czor2pxr` 的 1,342 文件字节一致、78 个依赖、16 个安装进程及原生任务回执；既有 wheel/sdist hash 和源快照保持原记录。

本次未新构建、未安装、未重跑 16 个安装进程或此前 162 项整合，也不把旧 sdist 说成包含新测试/文档快照。原生身份/API/会话保持与同产品构建证据一致；真实账号、付费 API、物理桌面和用户宿主重启边界不变。本地补正未实测 Windows 新运行，准确新 Head 的完整 native/ACP 和平台矩阵尚待发布后执行，成功后才开始第五轮。

## CI4-01 最终门禁与第五轮完整审查

上述本地补正随后发布为 [`ba34dd6d535024a968d824299d929485325fd622`](https://github.com/CareyChi/Box-Agent/commit/ba34dd6d535024a968d824299d929485325fd622)，完整 tree 为 `c750eb0b0ed15d887540c6668e161474c0c9cee3`，产品 tree 仍为 `538286ae5dd7750863265a8ee699372f387cad86`。[运行 48529265667](https://github.com/CareyChi/Box-Agent/actions/runs/48529265667) attempt 1 于 `2026-12-10T11:07:01Z` 完成，五个 job 全部 **success**；主会话于 `11:08:05Z` 独立核验后才启动第五轮完整只读审查。

| 准确 Reviewed Head 的 job | 实际结果 |
| --- | --- |
| `teamwork/local-ci`，`149092094754` | **15,999 native passed / 486 skipped / 0 failed，900.23 秒**；**243 ACP passed / 0 failed，12.19 秒**；锁定安装、编译、测试和 wheel/sdist 构建均成功 |
| Linux Python 3.10，`149092095198` | **1,057 passed / 0 failed / 0 skipped，316.88 秒** |
| Linux Python 3.12，`149092095350` | **1,057 passed / 0 failed / 0 skipped，308.11 秒**；分发包构建成功 |
| Windows Python 3.12，`149092095339` | **1,012 passed / 0 failed / 45 skipped，273.51 秒** |
| macOS Python 3.12，`149092095370` | **1,054 passed / 0 failed / 3 skipped，378.71 秒** |

兼容 reviewer 另读五份原始日志并确认准确 checkout、结果、rg、跳过与构建；runtime reviewer 另核对 native 四阶段。Windows 45 skip 为 42 个 POSIX PTY 和 3 个 shebang fixture；macOS 三个原生拒绝 fixture 的前提不成立，native 486 个条件 skip 保留。原 `42286536` / `48525246970` 的 failure 未覆盖，旧 Windows 内部超时阶段仍未知；新成功只证明本次门禁通过。CI4-01 验收补正关闭。

### 第五轮结论与发现

[fifth-review.md](../review/fifth-review.md) 完整审查原 `da029d4` base→本 Head 的 **74 个唯一路径**：runtime 19、terminal 17、compatibility 38，分区并集与 Git diff 一致。三份正式 report/findings/evidence-manifest 均完成并获主会话核验后才汇总。runtime、compatibility 无新 finding；terminal 确认两项 P2，整体 **REQUEST_CHANGES**，没有新增 P0/P1/P3。

| 新项 | 实际缺陷与对照 |
| --- | --- |
| T5-01 | 交互启动 `--attach` 未进入待发状态，首个 HTTP 和 native adopted files 缺引用；同进程 `/attach` 及独立无头 `-p --attach` 实际采用成功 |
| T5-02 | 活动 steering 缺失文件的 OSError 穿透并在 finally 重放，UI 回 idle 而 native run 仍活动；`/stop` 错报、下一输入被拒绝丢失，释放事件闸后旧工具仍完成 |

两项原始 HTTP、PTY、输入采用/原生日志均已核对。T5-02 最终 probe exit 0 是缺陷断言成立，不是产品通过；其早期两份探索脚本因等待前提错误 exit 1，原日志与失败状态保留。T5-01 的首场景已完整执行，但包含它的组合脚本整体 exit 1，未误记成功。

### 原触发关闭与本轮新执行

R4-01 初始 eager MCP 在真实生产 CLI、Agent 切换及随后回合保持工具；D4-01 文档与原生 Python/ACP 恢复属性一致。T4-01 的三种 Hook 队列与 pending 附件原触发关闭；C4-01 的原无条件普通 disposer OSError 后 registry 已提交、真实关闭状态、writer 由 host 释放及同 ID 后续任务均成立。前几轮原触发继续关闭；新 T5 与旧关闭边界分开，完整逐项表见正式报告。

| 本轮 reviewer 新执行 | 实际结果 |
| --- | --- |
| 生产 CLI 初始 MCP | **10 passed，44.82 秒**；6 交互、2 无头、2 无 profile；同批 wire/native/stdio 审计不另计用例 |
| 输入/待发/retry/跨目标 pytest | **9 passed，14.82 秒**；另有三种 Hook 队列和一附件原触发过程 probes |
| 原 disposer update/uninstall PTY | **2 passed，21.23 秒**；同进程后续任务及退出后另进程 resume |
| 普通/非普通关闭控制 | **5 passed / 35 deselected，2.14 秒**；另一个真实 native 状态/writer probe exit 0 |

这些组与远端 CI、作者测试和旧 focused 结果分别记录，不合计为唯一全库数量。未变运行时、auth/model/MCP 等路径完整重读，并核对源/环境/历史实证来源；以前的 196/83/293/120 等结果未标为本轮新运行。终端过程 probe 使用原 fixture.__wrapped__，未执行其他 pytest autouse；九项 pytest 正常使用完整 fixture 链。

### 安装来源与未完成边界

本 Head 与上述 `c7c323f` / `package-repair-final-czor2pxr` 产品及四个构建输入 blob 一致。兼容 reviewer 本轮重新核对全部 **1,342 文件、1,009 Skills、466 Python 文件、208,816,689 字节**的路径/长度/SHA-256，并重算现有 wheel/sdist hash；与前文记录一致。既有 78 依赖、16 installed CLI 进程、两次本地 native HTTP/SSE 和管理零请求回执按相同产品复用。未本地重建、重装或重跑 16 进程；当前准确 Head CI 的新构建单列，不把旧 sdist 写成包含最新测试/文档。

五固定身份/提示、原 `box_agent/llm` tree、版本 1.0.7、五入口和 native 请求契约保持；140 lock name/version 多重集合不变。没有真实 Office 登录/远端刷新、付费 provider、生产 MCP/marketplace、物理 CUA、native executable runtime 或用户宿主安装/重启/真实任务证据，Linux PTY 不代表用户 Windows/macOS 终端已实测。

当前是完整第五轮报告准备提交发布，尚未进行两项修复或 main 晋升；必须先发布全部报告，再统一修复并验证准确新 Head，不能把当前门禁成功写成两项 P2 已修复或最终交付批准。
