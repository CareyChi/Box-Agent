# 第四批修复的 CI 验收补正

本记录处理交付验收事件 **CI4-01**：第四批准确发布 Head 的 Windows 配置隔离测试在 `doctor --json` 的 25 秒子进程预算处失败。完整定向诊断结束后，才开始局部测试环境修正。这里不是第五轮代码审查，不改变前四轮完整报告、finding 数量或既有修复记录。

## 首次准确 Head 的完整结果

第四批发布提交为 [`42286536056b97351cbfeb923476ec9e3fdc06c1`](https://github.com/CareyChi/Box-Agent/commit/42286536056b97351cbfeb923476ec9e3fdc06c1)，parent 为 `eebe6fb6afc62ca3cacc69ccbeb068a0ab35477e`，本地对应 `1a9ae2eeada05530e03599c234d4b785e07d93ae`，完整 tree 为 `326822dc2e397da73d65868fae7554526f2bef8c`，产品 tree 为 `538286ae5dd7750863265a8ee699372f387cad86`。

[运行 48525246970](https://github.com/CareyChi/Box-Agent/actions/runs/48525246970) attempt 1 已结束，整体 **failure**。五个 job 均已取得完整结果，没有用原生 job 成功代替整个门禁成功。

| Job | 本次实际结果 |
| --- | --- |
| `teamwork/local-ci`，`149078152499` | **success**；15,999 native passed / 486 skipped / 0 failed，736.53 秒；随后 243 ACP passed / 0 failed，8.48 秒；G1.1 锁定安装、G1.2 编译、G1.3 测试和 G1.4 wheel/sdist 构建均成功 |
| Linux Python 3.10，`149078152588` | **success**；1,057 passed / 0 failed / 0 skipped，337.83 秒 |
| Linux Python 3.12，`149078152703` | **success**；1,057 passed / 0 failed / 0 skipped，347.13 秒；分发包构建成功 |
| macOS Python 3.12，`149078152428` | **success**；1,054 passed / 0 failed / 3 skipped，330.22 秒 |
| Windows Python 3.12，`149078152465` | **failure**；1,011 passed / 1 failed / 45 skipped，326.38 秒 |

唯一失败为 `tests/test_cli_experience_process.py::test_real_config_setup_and_doctor_keep_the_selected_file_isolated[False]`。Windows Server 2025 / Python 3.12.16 的父测试在原生 `subprocess.run(..., timeout=25)` 等待 `doctor --json` 时收到 `TimeoutExpired`。这不是依赖安装失败；其他用例结果和平台跳过都保留在原日志，未重跑旧 job 覆盖失败。

原始完整回执为 `fourth-repair-ci.json` 与五份 job 日志。Windows 原日志的只读副本 SHA-256 为 `a88ba7fcd0fd6878f9a657d562355ecbc1b3641c4d7ef0c38bf866f227a65f6e`，主文件与副本逐字节相同。

## 已证实的机制与 Windows 归因边界

配置隔离测试通过真实 CLI 读取选中配置、写入设置、运行 setup，再执行 doctor，断言所选配置路径和 API 模型 `wizard-selection` 正确、本地 HTTP 服务收到该模型，并确认另外两个配置文件字节不变。它没有浏览器安装、npm 包或 Chromium 状态断言。

生产 doctor 顺序执行配置、prompts、API、sandbox、MCP、browser 与 Obsidian 检查；JSON 在所有检查完成后一次性输出。其中可选 browser 调用真实 `npx -y playwright install --dry-run chromium`，自身允许 30 秒，超时转为 warning。`npx` 在 dry-run 前仍需解析 npm 包，而测试外层只等待 25 秒。MCP doctor 只查配置文件，未进入第四批 eager/deferred 初始加载流程；本调用链也未执行 Node 安装函数。

对 `eebe6fb6`→`42286536` 的只读源码比较确认：失败测试函数、共享 `terminal_process` fixture、doctor 入口及检查函数未变；conftest、runtime discovery、Skill 环境、Config 和终端 workflow 文件也相同。每个参数使用独立 BOX_AGENT_HOME，其 npm cache 在该目录下，不能把另一个参数通过归因于共享热缓存。

**已证明的是一个可重复的测试外部依赖耦合：25 秒外层无法容纳可选浏览器 30 秒等待。没有证明此次 Windows job 具体卡在 npm。** 原 Windows 日志没有 doctor 内部输出、阶段耗时、堆栈、进程树或 npm 日志；不能用 Linux 复现替代现场调用栈，也不能据此确定 DNS、runner 资源或某个外部服务器是原因。

## 定向只读诊断

诊断在冻结 `42286536` 的 Linux 环境执行，Python 3.12.16、Node v24.22.3、npm 11.21.3。探针导入原 fixture 与测试函数并执行原全部断言，未改产品、原测试、共享环境或旧证据。原函数直调未运行 pytest 的其他 autouse fixtures；原 `terminal_process` 自身的独立 home、配置和本地 HTTP 保留。registry 仅指向回环服务器，不提供包或 tarball，没有使用真实账号。

| 诊断场景 | 实际结果 | 耗时及协议观测 |
| --- | --- | --- |
| 快速 registry 404，原 `[False]` | 全部原断言通过 | 原 25 秒预算；全用例 8.507 秒，真实 registry `/playwright` 请求，本地 LLM 模型正确 |
| 快速 registry 404，原 `[True]` | 全部原断言通过 | 原 25 秒预算；全用例 7.610 秒，同样实际请求 registry |
| 延迟 registry，原 `[False]` | 在同一 doctor 调用处复现 `TimeoutExpired` | doctor 原 25 秒；含前序命令全用例 29.543 秒，本地 LLM 已收到正确模型 |
| 独立 doctor，允许内部超时结束 | exit 0，API ok，browser warning | 仅该诊断外层 40 秒；实际 32.772 秒，返回 `playwright dry-run timed out`；生产和原测试超时未改 |
| 局部 npm offline，原 `[False]` | 全部原断言通过 | 原 25 秒；8.523 秒，45 秒延迟 registry GET=0，本地 LLM 一次正确模型请求 |
| 局部 npm offline，原 `[True]` | 全部原断言通过 | 原 25 秒；8.755 秒，registry GET=0，本地 LLM 一次正确模型请求 |

offline 两个场景初始 npm cache 均不存在、PATH 未改；真实 npm 日志记录 playwright dry-run 和 `ENOTCACHED`，生产 doctor 按已有语义把该可选结果记为 warning。成功来自标准 npm 离线行为，不是替换 npx、mock doctor 或删除配置断言。

早期局部清空 PATH 候选也通过原用例，但会使 browser 报 npx missing，因此停止扩展该方案，采用保留真实 npx 的 offline 方式。完整诊断共六次原函数执行（五次通过、一次故意延迟复现失败），另有两次独立 doctor 验证；这些过程探针不算新增 pytest CI pass 数。延迟复现残留的 Linux npm 进程在释放回环响应后自行退出，未用强制清理信号；这不证明 Windows 当次存在相同进程状态。

诊断目录 `ci-fourth-windows-diagnosis` 保存 diagnosis.md、evidence-manifest.json、probe-results.json、offline-results.json、source-evidence.json、所有场景结果和原始 npm 日志。完整命令与各文件摘要可查，原失败和候选证据不覆盖。

## CI4-01 的最小补正

测试作者提交 `b47faa9cd9ccbc7438e097357d1fac6af56a2d1e` 已由主会话验收并集成为 **`3924778bef40101b58fb9e4438ad338587330f1d`**，完整 tree 为 `c43296fcaa20101a8961cbe0033ce03d9c3cc2df`，产品 tree 仍为 `538286ae5dd7750863265a8ee699372f387cad86`。唯一测试文件差异为两行新增、一行删除：只在该配置隔离测试自己的子进程环境副本中设置 `NPM_CONFIG_OFFLINE=true`，原内部 `run()` 使用该副本。

保留生产 doctor、真实 CLI/npx、本地 API、原 25 秒、全部断言与共享 fixture；不改 CI 全局环境或产品 browser 超时，也不安装依赖。作者 AST/对象检查和主会话 diff 核对确认范围，决策见 [decisions.md](../development/decisions.md) 的 D36。

### 实际修改后的验证

| 检查 | 实际结果 |
| --- | --- |
| Python 3.12.16，原测试两个参数 | **2 passed / 0 failed / 0 skipped，17.08 秒** |
| Python 3.10.22，同两个参数 | **2 passed / 0 failed / 0 skipped，17.39 秒** |
| 当前测试 `[False]`，45 秒延迟回环 registry | 原全部断言通过，7.539 秒；GET=0，本地 LLM 一次 `wizard-selection` 请求 |
| 当前测试 `[True]`，45 秒延迟回环 registry | 原全部断言通过，8.446 秒；GET=0，本地 LLM 一次 `wizard-selection` 请求 |

这是两个唯一 pytest 参数用例在两个解释器上的四条 passed 执行记录，另有两个过程探针场景，不叠加为四个独立 pytest 用例。

三条实际验证命令均在父环境移除 `NPM_CONFIG_OFFLINE` 与 `npm_config_offline`。过程探针加载本次工作树的真实修改后测试，不再从外层注入 offline，只提供延迟回环 registry 和观测。测试前后共享 `case['env']` 均没有 offline 键；PATH 未改、初始 npm cache 不存在，真实 npm 日志仍记录 dry-run 与 ENOTCACHED。因此成功由测试自身的局部副本产生，既没有依赖外部 env 覆盖，也没有污染原 fixture。

被执行测试文件的 SHA-256 为 `a6959786dd3726961880debfa7fd448b52075a28b2ce157c9d801407af13350d`，与最终作者提交及集成提交一致。旧诊断目录未改；新回执在 `ci-fourth-windows-repair/source-and-validation.json` 与 handoff.md，保留 pytest312/pytest310 的日志和 JUnit、modified-test-probe.log、两个场景 result.json 及原始 npm 日志。

工作目录为 `/workspace/scratch/d4bbcf5abbcf/box-repair-fourth-ci`。三条命令均带 `env -u NPM_CONFIG_OFFLINE -u npm_config_offline PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/workspace/scratch/d4bbcf5abbcf/box-repair-fourth-ci`；准确执行目标如下，完整 basetemp/cache_dir/JUnit/stdout 参数见上述 handoff：

```text
/workspace/scratch/d4bbcf5abbcf/box-validation-venv/bin/python -m pytest -q tests/test_cli_experience_process.py::test_real_config_setup_and_doctor_keep_the_selected_file_isolated
/workspace/scratch/d4bbcf5abbcf/box-python310/bin/python -m pytest -q tests/test_cli_experience_process.py::test_real_config_setup_and_doctor_keep_the_selected_file_isolated
/workspace/scratch/d4bbcf5abbcf/box-validation-venv/bin/python /workspace/scratch/d4bbcf5abbcf/ci-fourth-windows-repair/probe_modified_test.py
```

三条均 exit 0。验证平台仍是 Linux，尚未在新的 Windows runner 上验证这次修正；本节不把局部通过写成整个远端门禁已恢复。

## 安装证据与后续门禁

本次只修改测试环境和本文档。主会话核对 `c7c323f` 至 `3924778` 的 `box_agent`、pyproject、uv.lock、README 和 MANIFEST 无差异；作者也核对 workflow、原 preflight 目录及所有其他 tracked 路径保持。产品 tree 与构建输入相同，因此沿用 `package-repair-final-czor2pxr` 的既有产品安装证据。

该证据仍属于冻结源 `c7c323f78303d7da4b3f83602cc7ab174f135eaa`：1,342 个产品文件的 Git/两包/安装路径与字节一致、78 个依赖兼容、16 个安装进程通过、两次本地原生任务和管理零请求；wheel SHA-256 为 `6005db7950c0b5b6c35ceb8265a7fa465ac4be87a80b0c2fbc6e44e5792a5084`，sdist 为 `9b1a268401c6050a03afcd8062fceb3798653595eaefcf20304543e119723bff`。完整既有记录见 [acceptance.md](../development/acceptance.md)。

本次没有新构建/安装、重跑 16 个安装进程或重跑此前 162 项整合；复用的是相同产品的证据，不声称旧 sdist 含有新的测试/文档快照。原生身份、版本、API、会话格式和产品行为保持。真实 Office 账户、付费 API、物理桌面、native executable runtime 或用户宿主重启的验证边界也没有扩大。

修正批提交推送后，准确新 Head 必须重新完成整个 native/ACP preflight 与平台矩阵，成功后才开始第五轮完整只读审查。当前第五轮尚未开始，main 未晋升。若新 Windows 检查仍失败，应补齐子进程和阶段证据再判断，不把此次离线机制复现当作未经验证的最终归因。
