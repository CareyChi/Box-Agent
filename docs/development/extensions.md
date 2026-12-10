# Terminal Skill 与原生 Python 插件生命周期

## 2026-12-10 更新

新增 `box_agent/terminal_extensions.py`，终端通过 `ExtensionRegistry` 管理本地 Skill 和原生 Python 插件包。实现使用原有 `SkillLoader`、`SkillRuntime`、`PluginDescriptor`、`PluginRuntime`、Tool、Hook 和 Session Log；未修改模型请求格式、Box-Agent 身份、版本、基础系统提示词或原有内置插件目录。

终端的命令解析与显示由 CLI 适配层完成，安装记录、文件复制、作用域选择、Git 更新和运行时描述符加载由服务统一处理。插件包格式是本项目的 Python 扩展格式，不表示能够加载 Claw/Rust 二进制插件。

## 可观察行为

| 操作 | 结果 |
| --- | --- |
| Skill install | 解析原生 `SKILL.md`，复制本地 Skill 目录与资源，记录明确安装的作用域 |
| Skill uninstall | 隔离本作用域安装副本并保存注册表；保存失败恢复原位置，成功后清理副本，保留源目录和原包 builtin |
| Skill reload | 在原来的 loader 对象上调用原生异步刷新；工具与 SkillRuntime 继续共享这个对象 |
| Skill show | 返回完整正文、来源和原生可用性 metadata；查看不会激活 Skill 或修改会话历史 |
| Plugin install | 从本地目录或 Git 克隆创建 Box 管理的安装副本，校验原生描述符并启用 |
| Plugin show / list | 读取安装记录，显示来源、版本、revision、作用域、启用状态及当前项目是否实际选中 |
| Plugin enable / disable | 保存下一次 native runtime 使用的描述符集合 |
| Plugin update | 显式重新读取原来源，校验新包后替换安装副本，保持启用状态 |
| Plugin uninstall | 先保存移除记录后的注册表，再关闭当前会话；原生 disposer 完成后移除安装副本，重开后没有该包提供的工具或 Hook |

安装即启用是用户显式 `install` 的一部分。项目中出现一个 manifest、Python 文件或者项目设置文件，不会自动安装或启用 Python 插件。

## 命令

交互终端与离线管理命令使用同一服务。离线操作不需要模型 API key。

```text
/skills install ./my-skill --scope user
/skills install ./my-skill/SKILL.md --scope project
/skills list
/skills show my-skill --scope project
/skills reload
/skills uninstall my-skill --scope project

/plugins install ./my-plugin --scope user
/plugins install https://example.org/team/my-plugin.git --scope project --ref main
/plugins list
/plugins show example.echo --scope project
/plugins disable example.echo --scope project
/plugins enable example.echo --scope project
/plugins update example.echo --scope project
/plugins uninstall example.echo --scope project

box-agent skills install ./my-skill --scope project
box-agent plugins install ./my-plugin --scope user
box-agent plugins list
```

普通本地目录按快照安装。需要以本地 Git 仓库作为可更新来源时，使用 `git+` 前缀，例如 `git+/absolute/path/repository`。远程 Git URL 可直接使用，也可加 `git+` 前缀。`--ref` 接受分支、tag 或 commit ID；更新未指定新 ref 时继续使用原记录。固定 commit 的更新继续固定在该 commit。

Git 网络访问只发生于显式 install/update。启动、list、show、enable 和 disable 不运行 Git，也不执行后台下载。安装副本不包含 `.git`；列表中的 revision 是已安装提交 SHA。本地普通目录的 revision 是安装快照 ID，更新时重新复制当前源文件。

Git 使用现有凭据助手或 SSH 登录。HTTPS URL 中的用户名、密码、查询参数不会作为安装来源持久化；这类输入会要求改用凭据助手。服务不会自动运行 pip、包管理器、安装脚本或子模块下载。插件依赖的 Python 库需要已经存在于当前 Box-Agent 环境。

## 目录、作用域和优先级

| 内容 | 位置 |
| --- | --- |
| 扩展注册表 | `BOX_AGENT_HOME/config/terminal-extensions.json` |
| 插件安装副本 | `BOX_AGENT_HOME/plugins/terminal-packages/<installation_id>` |
| user Skill | `BOX_AGENT_HOME/skills/<name>/SKILL.md` |
| project Skill | `<workspace>/.box-agent/skills/<name>/SKILL.md` |
| Skill 卸载暂存 | 对应 `skills` 目录旁的 `terminal-skill-removals/<id>`，不在 Skill 扫描范围内 |

未设置 `BOX_AGENT_HOME` 时沿原生路径使用 `~/.box-agent`。project 插件的副本同样位于 Box 状态目录，注册表保存其 workspace 的绝对路径；不从项目目录读取 Python 启用清单。其他 workspace 不能自动取得这个 project 插件。

同名插件的 project 记录优先于 user 记录；project 记录被 disable 时会明确屏蔽同名 user 插件，避免停用后又继承一个仍在运行的版本。卸载 project 记录后恢复 user 记录的选择。操作始终使用给定 scope，默认 scope 为 user。

Skill 的 project 源优先于 user 源；原有 trusted plugin/expert 源的优先级保持在它们前面，原生 reserved builtin 规则继续生效。普通 builtin 可以被用户 Skill 以原生方式覆盖，但卸载只移除安装副本，随后 builtin 重新可见。`roadmap` 等原生保留名字不能安装为替代品。

现存的手工安装目录不会被 install 覆盖，也不会被 uninstall 删除。只有注册表中明确记录的本作用域 Skill 可以卸载。复制会排除 `.git`、`.venv`、`__pycache__` 和 `.pyc`；包内符号链接与包含目标安装目录的源路径不能作为安装快照。注册表原子写入并复用原生跨进程 writer lock，避免同时发起的扩展命令覆盖对方状态。

Skill 卸载在同一 writer lock 内将安装目录重命名到同文件系统的暂存位置，再保存删除记录后的注册表。保存失败会把目录移回原位置，原生发现、已加载指令和注册记录继续有效；恢复写入后可正常重试卸载、重新安装。旧版本已留下的缺失副本记录可以通过卸载清理，随后重新安装只产生一条本作用域记录；安装不会给已有注册记录追加副本，其他作用域记录保持。重命名被拒绝会直接报告错误，不改注册表，也不会把其他文件错误当作“目录已不存在”。

## Python 插件格式

目录至少包含 `box-plugin.json` 和一个 Python 入口文件。例如：

```json
{
  "manifestVersion": 1,
  "name": "example.echo",
  "version": "1.0.0",
  "entrypoint": "plugin.py:descriptors",
  "description": "An echo tool registered through the native session plugin API"
}
```

`entrypoint` 指向包内相对 `.py` 文件和一个同步、无参数函数。该函数返回一个 `PluginDescriptor` 或描述符序列。描述符 ID 必须等于 manifest name 或使用其 `name.` 子命名空间，version 必须和 manifest 一致。依赖、生命周期、能力类型和工厂约束由原生 PluginHost 校验。

一个可运行的工具与 Hook 包如下：

```python
from box_agent.hooks import BaseHook
from box_agent.plugins.builtins import SessionInitializerPort
from box_agent.plugins.descriptors import PluginDescriptor, PluginScope
from box_agent.tools.base import Tool, ToolResult


class EchoTool(Tool):
    name = "extension_echo"
    description = "Echo text supplied by the user"
    parameters = {
        "type": "object",
        "properties": {"text": {"type": "string"}},
        "required": ["text"],
    }

    async def execute(self, text: str) -> ToolResult:
        return ToolResult(success=True, content=text)


class EchoHook(BaseHook):
    async def on_tool_result(
        self, *, tool_call_id, tool_name, success, content, error,
    ):
        if tool_name == "extension_echo":
            return "Echo: " + content, error


class EchoExtension:
    def __init__(self, context):
        self.resources = context.dependencies["session.resources"]

    async def prepare(self):
        self.resources.tools.append(EchoTool())
        self.resources.hooks = [*(self.resources.hooks or []), EchoHook()]


def descriptors():
    return (
        PluginDescriptor(
            plugin_id="example.echo.session",
            version="1.0.0",
            capabilities=(SessionInitializerPort,),
            dependencies=("session.resources", "session.hooks"),
            scope=PluginScope.SESSION,
            context_factory=EchoExtension,
        ),
    )
```

这里依赖 `session.hooks`，使添加工具与 Hook 发生在原生 session 准备完成之后、Agent 构造之前。需要连接或子进程的扩展应提供原生 `disposer`；该 disposer 由 PluginHost 在对应生命周期结束时调用。run 级扩展可使用既有 `AgentRunBindingPort`。本格式不另建能力注册协议，也不自动创建自定义 capability bindings。

包通过独立模块命名空间加载，`from .helpers import ...` 可以引用入口文件同目录中的模块，不向全局 `sys.path` 添加源目录。只有明确安装、启用且在当前 workspace 生效的记录参与启动加载。list/show 不 import 这些模块。普通源目录后续被改写不会影响当前安装副本，必须执行 update 才会读入新内容。

## 会话生命周期与历史

原生 `PluginRuntime` 的描述符集合在启动时确定。CLI 通过 `registry.create_runtime()` 创建运行时，再传入 `AgentSession.open(runtime=...)`；CLI 必须在结束和 open 失败时显式关闭这个借入的 runtime。

传入当前 session 的插件变更先准备候选目录、检查 manifest、加载候选描述符、验证整个依赖集合，并确认当前会话可以关闭。候选验证或注册表保存失败时，旧 session 和已启用插件继续运行，历史与注册表保持原样；本次准备的新安装副本会被清理，旧插件的 disposer 不会被调用。候选注册表原子保存成功后，服务关闭当前 idle session 与它独占的 native runtime。更新或卸载的旧安装文件在原生关闭完成之后才移除。命令回执包含：

```json
{
  "committed": true,
  "cleanup_errors": [],
  "restart_required": true,
  "session_closed": true,
  "effective": "reopen_session"
}
```

CLI 随后在原有 finally 中关闭它持有的 Session Log，再使用同一个 ID 重开。`session_closed` 取已完成原生关闭的实际 session 状态，不表示 Session Log writer 已释放；服务返回时另一个 writer 仍会被原生锁拒绝。离线调用没有当前 session，其回执是 `effective: "next_session"`。另一个仍运行中的终端持有自己的旧 runtime，需要重开才能取得变更；服务不宣称跨进程实时卸载。共享 runtime 还有其他活动会话或当前 turn 尚未结束时，不会关闭它们来完成命令。

已提交的插件操作共享原生关闭交接：install、update、enable、disable 和 uninstall 中，session/process disposer 的普通异常由原生 Host 汇总为 `PluginCleanupError`，Host 继续其余 disposer 并将已处理实例标记为 disposed。服务保留该汇总错误，再次调用对应的原生 `aclose()` 完成剩余关闭状态与 runtime 登记清理；原生标记过的 disposer 不重复执行。最后返回已提交回执，CLI 显示诊断并重开同 ID，后续任务使用已保存的描述符集合。这一边界只处理递归嵌套后全部由普通 `Exception` 构成的 `PluginCleanupError`；`CancelledError`、含非普通 `BaseException` 的汇总、其他关闭错误及再次关闭本身的错误继续向上传播，不产生成功回执。

`cleanup_errors` 保留按阶段发生的诊断，关闭错误和后续目录删除错误可以同时出现：

| 来源 | 条目格式 |
| --- | --- |
| 原生 session 关闭 | `{ "stage": "session_close", "error": "plugin cleanup failed: <实际汇总错误>" }` |
| 原生 process/runtime 关闭 | `{ "stage": "runtime_close", "error": "plugin cleanup failed: <实际汇总错误>" }` |
| 旧安装目录删除 | `{ "path": "残留目录", "error": "实际错误" }` |

Plugin update/uninstall 在注册表成功提交并完成原生关闭后，旧安装目录的删除若出现 `OSError`，仍返回 `committed: true` 及必要的重开字段，并在 `cleanup_errors` 中列出 `{ "path": "残留目录", "error": "实际错误" }`。CLI 显示诊断后按已经提交的注册表重开：update 使用新版本的 Tool/Hook，uninstall 不再加载旧插件。残留旧目录不在注册表中，不会被自动加载；回执列出的目录可在文件占用解除后清理。这里不回滚已提交动作，也不会将清理问题报告成保存失败。

Skill 卸载也返回 `committed` 和 `cleanup_errors`。提交后的清理失败只会在扫描根之外留下暂存副本；user/project 原生目录发现和新的安装不再读取它。注册表保存失败则继续抛出原错误并恢复原安装，没有已提交回执。

注册表保存失败的回归覆盖 install、update、enable、disable、uninstall 五种操作，使用真实 `AgentSession`、插件 Tool、Hook 与 disposer，验证失败后仍可继续任务和调用原工具。POSIX PTY 测试还从实际 CLI 注入保存错误，继续完成插件工具调用及后续任务，再解除错误、成功禁用并重开同一 Session Log ID；原有历史保留，禁用后的请求不再提供该工具。

提交后的目录删除失败和普通 disposer 异常分别覆盖 Plugin update/uninstall 的原生服务及真实 POSIX PTY。测试核对当前进程同 ID 重开、更新后实际 v2 Tool/Hook 结果、卸载后的工具列表、连续两个后续任务、用户源文件字节及每个实例恰好一次的 disposer。原生服务还覆盖五种插件变更的关闭交接、session 与 process 同时清理失败、关闭与目录错误同时保留、第二 writer 拒绝，以及取消和其他异常传播。Skill 回归覆盖 user/project 保存拒绝后的文件和注册表还原、原生 discovery、重试/重装、清理残留不可见，以及已有缺失副本与重复记录的清理。

Skill 的目录更新不要求替换 loader。`bind_skills(session)` 对同一 native loader 刷新。CLI 为更新目录显示和选择器，也可在命令后重开同一 session。

恢复 project Skill 时，绑定必须发生在 native `prepare_tools` 的恢复步骤之前。`create_runtime()` 添加一个 native session 插件，以原有 base-tools factory 为入口，在 SkillRuntime 恢复前加入 project 源；没有改写引擎准备次序。终端使用原生已提供的 `allow_partial_restore=True`，不可用的旧 Skill 引用不阻断会话恢复。交互卸载还调用公开的 `Agent.deactivate_skill_instructions`，撤销已卸载来源及失效依赖的活动引用，追加 `skill/change` 记录。已经持久化的历史指令消息不被删除或替换，固定系统提示词也不受这套生命周期修改。

## 共享服务接口

```python
registry = ExtensionRegistry(workspace)

registry.list_plugins()                         # list[dict]
registry.show_plugin(name, scope="user")         # dict
registry.load_enabled_descriptors()             # tuple[PluginDescriptor, ...]
registry.create_runtime()                      # PluginRuntime + early Skill binding

await registry.manage_plugin(
    action, name="", source=None, scope="user", ref=None, session=None,
)
await registry.manage_skill(
    action, name="", source=None, scope="user", session=None,
)
await registry.bind_skills(session)
```

插件行包含 `name`、`version`、`manifest`、`scope`、`workspace`、`enabled`、`effective`、`source`、`revision` 和 `path`。Skill list 包含原生 catalog metadata 与安装记录；`managed_scope` 和 `uninstallable` 说明当前可见来源是否归本服务管理。Skill show 返回 `{"skill": metadata, "content": skill.content}`，正文位于顶层 `content`，明确指定 scope 时显示该安装副本；metadata 保留原生 disabled/broken 字段，`available` 表示该来源目前在启用 catalog 中实际可用。查看不选择或激活 Skill。Skill 功能在会话配置中关闭时，绑定返回 `available: false` 和原因，不会偷偷改动用户配置。

## 开发验证与边界

`tests/test_terminal_extensions.py` 覆盖：

- user/project Skill 覆盖、共享 loader 原地刷新、同 scope 精确查询、builtin 和手工目录保留。
- 真正使用 project Skill 后卸载；交互和离线两种删除方式都能用同一 Session Log 恢复，历史指令内容仍在。
- 使用完整 native base-tools factory 的恢复路径，确认 project 绑定早于 Skill 引用恢复。
- 本地 Python 包实际创建 Tool 与 Hook，运行 Agent 循环，结果被 Hook 处理并写入 Session Log。
- disable、enable、uninstall 后的同 ID 重开、实际工具可见性、native disposer 执行和卸载后的再次运行。
- 本地 Git 仓库两个 commit 的显式更新，新工具与 Hook 版本实际生效，旧历史保留；禁止启动时调用 Git 的断言。
- 无效候选依赖不影响已运行会话；依赖者尚启用时不能卸载被依赖插件；不关闭共享 runtime 的其他会话。
- 未安装项目 Python 不执行、scope 不跨项目、原源文件变化不自动执行、符号链接与递归安装源失败。

验证使用本地包、本地 Git fixture、离线 LLM 和真实原生 session/tool/hook 路径；不访问真实账号、第三方远程 Git 或付费模型。这证明源代码层的生命周期。安装到发布包、Office 宿主重启和真实第三方插件运行需要分别记录其完成状态。
