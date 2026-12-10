# 开发与审查验收记录

日期：2026-12-10。首次正式审查前的开发验收、首轮修复验证和第二轮审查所用精确 Head 的门禁分别记录，不替代完整审查报告。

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
