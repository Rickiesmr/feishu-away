---
group: 001-feishu-away
num: 2
order: 2
title: 设计：文件拆分、hook 与单向门
summary: 插件分三层（hook 适配 / 本机文件协议 / 常驻飞书桥），状态只放 ~/.feishu-away/；hook 用 sh 写法先选解释器（python3 不行就 python）再 exec，兼顾 Win 和 Mac、脚本不在时也退出 0；在 devflow 项目里整体让路。
---

## 流程图

```mermaid
flowchart LR
    CC["Claude Code 事件"]:::start --> H["hook 入口<br/>feishu_away_hooks.py"]:::step
    H --> D{"该不该走飞书<br/>（纯函数 route）"}:::decide
    D -->|不走| X["不输出，退出 0"]:::branch
    D -->|走| R["写请求<br/>~/.feishu-away/requests/"]:::step
    R --> B["飞书桥（常驻）<br/>feishu_away.py run"]:::step
    B --> F["飞书卡片"]:::step
    F --> C["手机点击 / 打字"]:::step
    C --> B --> A["answers/ 首次点击"]:::step
    A --> H2["hook 读到答案、输出决定"]:::gate
```

## 背景与目标

见 spec.md。设计目标：
1. 同事那台没装 devflow 的电脑（Win 或 Mac）上，从 hook 到飞书一条路通；
2. 平时（离开模式关）每个 hook 1 秒内返回、不碰网络；
3. 飞书这一路出任何错都退回电脑上问，绝不卡住会话；
4. 和 devflow 装在同一台电脑时，同一件事只有一方处理。

## 不做什么

同 spec.md「不做什么」。另外：不做 MCP 服务器（只需 hook 和命令）；不做子代理。

## 整体结构（3b 文件拆分）

```
.claude-plugin/marketplace.json          市场 feishu-away（单向门）
plugins/feishu-away/
  .claude-plugin/plugin.json             名字、版本（版本号只写这一处）
  hooks/hooks.json                       六个事件（见「hook 输入输出」）
  hooks/feishu_away_hooks.py             hook 入口：读 stdin → 解析成 Event → route() → 执行 → 输出；只用标准库
  tools/feishu_away_remote.py            本机文件协议 + 判定（纯函数）；hook 和飞书桥共用；只用标准库
  tools/devflow_compat.py                只读 devflow 的文件，回答“这件事该不该让给 devflow”；只用标准库
  tools/usage_limit.py                   从 devflow 原样搬：额度说明、几点重置、autoContinueAtUsageLimit
  tools/feishu_away.py                   飞书桥 Bridge 类 + 命令行（setup/status/start/stop/away/test/run/doctor）；lark-oapi 只在 LarkSender 和 run 里延迟 import
  commands/setup.md、away.md、doctor.md   三个斜杠命令（命令文件，用户手打；away.md 里埋 <!-- feishu-away-cmd -->）
  skills/feishu-away/SKILL.md            离开模式下 Claude 怎么做（短）；description 只写 feishu-away 的离开模式
  skills/feishu-away/references/setup-guide.md       建飞书应用、给管理员的申请说明
  skills/feishu-away/references/troubleshooting.md   出问题时查什么
README.md（仓库根）                       同事安装、更新、卸载、前提（Python、Git Bash）
tests/test_feishu_away.py                验收测试（已锁定）
```

**从 devflow 搬什么、改什么：**

| devflow 里 | 到这里 | 改动 |
|---|---|---|
| `devflow_remote.py` | `feishu_away_remote.py` | 目录换成 `FEISHU_AWAY_HOME` 或 `~/.feishu-away`；项目键按 git 根；`set_away` 只在已绑定时打开；启动权改成原子锁；`save()` 写 config.json 后补 600；读环境变量里的测试时限；加 stats |
| `devflow_feishu.py` | `feishu_away.py` | Bridge 加 `heartbeat()`；`on_text` 绑定后不再改绑、记 `owner_name`；`setup` 加 `--print-command`、`--rebind`、`FEISHU_AWAY_SECRET_STDIN`；`run --fake`；脚本文件没了就退出；加 `doctor` |
| `devflow_hooks.py` 里离开模式那几个函数 | `feishu_away_hooks.py` | 去掉核验台、activity、卡口、skill 检查；`ask()` 不要了（devflow 自己的卡口才用）；加 devflow 让路、中文开关、等待上限 |
| `usage_limit.py` | 原样 | 只改提示里的命令名 |
| `references/feishu.md`、`commands/away.md`、`feishu.md` | SKILL.md + references + commands | 去掉核验台和 devflow 的段落 |

**对外接口（测试依赖，改了要同步改测试常量）：**
- `Bridge(sender, cfg)`；`heartbeat(connected: bool)`；`step()`；`on_click(open_id, rid, act, form) -> dict`（给飞书回调的提示）；`on_text(open_id, text, msg_id)`。
- Sender：`send_card(open_id, card, uuid) -> message_id`（uuid 用请求 ID，飞书据此去重）、`patch_card(message_id, card)`、`send_text(open_id, text)`、`add_reaction(message_id, emoji) -> reaction_id`、`delete_reaction(message_id, reaction_id)`。
- 表单字段：补充说明 `text`，选择题第 i 题 `q{i}`；单选用 `select_static` 带 `initial_option`（默认推荐项），多选用 `multi_select_static`。
- 飞书上的文字指令：“离开”“回来”“状态”；没有在等的卡片时回帮助文字；两张以上在等时回“有几处在等你回复，请在对应的卡片里写”。

**领域模型（principle-model-the-domain）**：请求种类和按钮动作是封闭集合，用 `Literal` 写死，不散在 if 里：

```python
Kind = Literal["permission", "question", "reply", "notice"]
Act  = Literal["allow", "deny", "local", "reply", "go", "end", "answer", "ok"]

@dataclass(frozen=True)
class Event:                     # hook 入口一次解析好，之后只信它（principle-boundary-discipline）
    mode: str                    # session-start / permission / question / stop / stop-failure / prompt
    session_id: str
    cwd: Path
    tool_name: str = ""
    tool_input: dict = field(default_factory=dict)
    said: str = ""               # Stop 的 last_assistant_message（老版本从 transcript 取）
    stop_hook_active: bool = False
    background: tuple = ()       # Stop 的 background_tasks
    prompt: str = ""
    error: str = ""

Route = Literal["skip", "yield_devflow", "phone"]
def route(ev: Event, now: float, files: Snapshot) -> Route   # 纯函数：读好的文件快照进、结论出，测试和 hook 都用它
```

`Snapshot` 是 hook 入口一次读好的 `config.json`、`away.json`、`bridge.json` 和 devflow 的三个文件。

## 命令与状态文件（3d）

### 斜杠命令

| 命令 | 参数 | 不带参数时 |
|---|---|---|
| `/feishu-away:setup` | 无 | 先跑 `status`，只做没做的；给出建应用步骤、给管理员的申请说明；打印一条带解释器绝对路径的终端命令让用户自己输 Secret |
| `/feishu-away:away` | `[接着要做的事 \| 关]` | 开离开模式；有做到一半的任务就接着做 |
| `/feishu-away:doctor` | 无 | 跑 `doctor`，逐项说没过的怎么修 |

### 飞书桥命令行 `python tools/feishu_away.py <动作>`

| 动作 | 说明 |
|---|---|
| `setup [--print-command] [--rebind]` | 交互填 App ID、Secret（getpass）、电脑名、feishu/lark、是否一律中文；`--print-command` 只打印给用户复制的那条命令；`--rebind` 清掉绑定的人 |
| `status` | 配置、绑定的人（名字和 open_id）、飞书桥、离开模式、已回到电脑的项目、在等的事、表情权限、卡片统计 |
| `start` / `stop` | 后台起 / 停飞书桥 |
| `away on --project <路径>` / `away off` | 没绑定时不打开，退出码 1 |
| `test` | 发测试卡片等点“收到”，顺带验表情 |
| `run [--fake]` | 前台跑飞书桥；`--fake` 不连飞书（测试用） |
| `doctor [--json]` | 自检；全过写 `doctor.json`，退出码 0；`--json` 输出 `{"ok": bool, "items": [{"id", "ok", "level", "msg", "fix"}]}` |

### 状态文件（都在 `~/.feishu-away/`，`FEISHU_AWAY_HOME` 可换；不写用户项目）

| 文件 | 谁写 | 字段 | 缺字段时 |
|---|---|---|---|
| `config.json` | setup、飞书桥（绑定） | `app_id`、`app_secret`、`machine`、`domain`（feishu/lark）、`open_id`、`owner_name`、`bridge_python`、`chinese_only`（默认 false）、`emoji_read`（默认 Get）、`emoji_done`（默认 DONE） | 解析失败当没配置 |
| `continued-<会话>`、`stop`、`*.tmp` | Stop hook、hook、写文件时 | 被飞书回复拦回去的标记；写给某个 pid 的停止指令；原子写的临时文件 | 飞书桥 gc 删 2 天前的 |
| `away.json` | 命令行、飞书桥（只整体写开 / 关） | `on`、`at`、`by`、`project`、`epoch` | 当关着 |
| `here/<项目键>.json` | prompt hook、飞书桥（回电脑处理） | `name`、`at`、`epoch` | — |
| `interp.json` | SessionStart hook | `python`（sys.executable）、`version`、`lark`（能否 import） | doctor 提示开个新会话 |
| `bridge.json` | 飞书桥每轮（1 秒） | `pid`、`beat`、`connected`、`version`、`error`、`react_error` | 当不在 |
| `bridge.lock` | 要拉起飞书桥的一方（O_EXCL 独占创建） | `pid`、`at`；15 秒后算过期 | — |
| `doctor.json` | doctor 全过时 | `version`（插件版本）、`at` | 当没过 |
| `stats.json` | 飞书桥 | `cards`、`clicks`（只计非测试） | 当 0 |
| `requests/ sent/ answers/ acks/ done/ reacts/` | 同 devflow 协议 | 同 devflow（见 `feishu_away_remote.py` 文件头） | — |
| `bridge.log` | 飞书桥 | 启动、出错 | — |

doctor 检查项（`level` 为 fail 的没过就整体不通过；warn 只提醒）：

| id | 查什么 | level | 没过时的 fix |
|---|---|---|---|
| `python` | interp.json 里 hook 用的解释器、3.8+ | fail | 装 Python 3；开个新会话让 hook 记录 |
| `gitbash` | 仅 Windows：有 Git Bash（hook 靠它跑） | fail | 装 Git for Windows |
| `lark` | hook 的解释器和 `bridge_python` 能 import lark_oapi 1.5+ | fail | `"<那个解释器>" -m pip install lark-oapi` |
| `claude` | `claude --version` ≥ 2.1.78 | fail | `claude update` |
| `autocontinue` | autoContinueAtUsageLimit 没被关 | warn | 在 settings 里删掉 false |
| `config` | config.json 有、能解析、有 app_id 和 Secret | fail | 运行 `/feishu-away:setup` |
| `config_perm` | 非 Windows 上 600 | warn | doctor 直接 chmod 修好 |
| `bound` | 绑定了人，显示名字 | fail | 在飞书上给机器人发一句话 |
| `bridge` | 心跳新鲜且已连上 | fail | `start`；看 bridge.log 的错误码 |
| `react` | 心跳里没有 react_error；没记录时提示跑 test | warn | 开 `im:message.reactions:write_only` 并发版 |
| `devflow_app` | devflow 在用时，两边 app_id 不同 | fail | 另建一个飞书应用 |

测试里 `FEISHU_AWAY_DOCTOR_ASSUME` 列出的 id 当作已通过（跟机器有关的项）。

项目键 = `"p-" + sha1(规范化后的 git 根，没有就是会话目录)[:12]`；项目名 = 它的目录名。

文件写法：目录用 0o700 建；`config.json` 的临时文件用 `os.open(…, 0o600)` 建再替换，Secret 不会有一刻是 0644。

测试用的环境变量（只调时限和隔离，不改逻辑）：`FEISHU_AWAY_NO_SPAWN`、`FEISHU_AWAY_SPAWN_LOG`、`FEISHU_AWAY_MAX_WAIT`（默认 85800 秒 = 23 小时 50 分）、`FEISHU_AWAY_BRIDGE_GRACE`（默认 30）、`FEISHU_AWAY_BRIDGE_FRESH`（默认 20）、`FEISHU_AWAY_DOCTOR_ASSUME`、`FEISHU_AWAY_SECRET_STDIN`。

### hook 输入输出

启动写法（实验 E2、E6、E7 定稿）：

```json
{"type": "command", "timeout": 86400,
 "command": "S=\"${CLAUDE_PLUGIN_ROOT}/hooks/feishu_away_hooks.py\"; [ -f \"$S\" ] || exit 0; py=python3; \"$py\" -c \"\" 2>/dev/null || py=python; exec \"$py\" \"$S\" permission"}
```

- 先确认脚本在：插件升级后旧缓存被清时，Python 打不开脚本会返回退出码 2，Claude Code 会把它当“拦截”（UserPromptSubmit 挡掉每条消息、Stop 不让结束）。脚本不在就直接退出 0。
- 先选定解释器再只跑一次：`python3 -c ""` 能跑就用 python3（Mac），否则用 python（Windows 上 python3 是商店占位程序）。不用 `a || b`：真 python3 出错时会再跑一遍 python，而 stdin 已经被读空。
- `exec`：python 替换掉 sh，用户按 Esc 或超时时 Claude Code 杀掉的就是 python 本身，不留孤儿进程继续写等待心跳。
- **解释器记录**：SessionStart hook 把 hook 实际用的 `sys.executable`、版本、能否 import lark_oapi 写进 `~/.feishu-away/interp.json`。setup 打印的命令就用装了 lark-oapi 的那个解释器（`config.json` 记 `bridge_python`）；飞书桥优先用 `bridge_python` 启动，没有再用 hook 的解释器。doctor 读 interp.json 检查“hook 用的解释器”和“飞书桥用的解释器”，修复命令写成 `"<该路径>" -m pip install lark-oapi`。

| 事件 | matcher | 读 | 输出 | 超时 |
|---|---|---|---|---|
| SessionStart | — | cwd、session_id | `additionalContext`：没过 doctor 时提示一次；离开模式开着时说明；顺手拉起飞书桥 | 15 |
| PermissionRequest | — | tool_name、tool_input、cwd | `decision.behavior` allow / deny（deny 带 message）；不走飞书时不输出 | 86400 |
| PreToolUse | `AskUserQuestion` | tool_input.questions | allow + `updatedInput`（原题 + answers，多选用逗号连）；中文开关开且不是中文时 deny | 86400 |
| Stop | — | last_assistant_message、stop_hook_active、background_tasks | `decision: block` + reason（用户的话）；不走飞书时不输出 | 86400 |
| StopFailure | — | error、last_assistant_message | 不输出（Claude Code 不看）；发通知 | 30 |
| UserPromptSubmit | — | prompt、cwd | 不输出；用户打字时把项目记进 here | 15 |

所有 hook：入口 `try/except` 全包，出错写 stderr、退出码 0、不输出（Claude Code 照常在电脑上问）。`onFailure` 不设（默认放行）。

Stop 的顺序：先判断会不会 block（中文检查、飞书回复）；确定这一轮正常结束（不 block）时才 `finish_acks()` 把“已读”换成“完成”。被检查拦回去的那一轮不算做完（devflow 原来是先换表情再查中文，搬过来要调换）。

### 和 devflow 共存（R-009）

Claude Code 对同一事件的多个 hook **并行**跑，多个 Stop / PermissionRequest 的决定怎么合并文档没写（已查官方 hooks 文档）。所以不能靠“谁先返回”，只能一方整体让路。`devflow_compat.should_yield(ev, files)`：

**devflow 在用**：`~/.claude/settings.json` 的 `enabledPlugins` 里有 `devflow@…` 且为 true；`enabledPlugins` 里根本没有 devflow 条目时，看 devflow 的飞书配置（`$DEVFLOW_HOME` 或 `~/.devflow` 下 `feishu/config.json`）在不在。明确为 false（用户停用了）就当不在用。
**devflow 项目**：照 devflow 的 `find_root`：往上找到 `.devflow` 目录；家目录下的 `.devflow` 没有 `state.json` 时不算。
**devflow 会发**（照 devflow 的 `wanted` + `bridge_ready`）：devflow 的 `away.on`、已绑定、飞书桥心跳 20 秒内且 `connected`、这个项目（devflow 的键：devflow 项目根，没有就会话目录；认 `DEVFLOW_HOME`）不在 devflow 的 `here` 里。

规则（devflow 不在用时全部跳过）：
1. devflow 项目 → 本插件六个 hook 全部让路（devflow 的 Stop 有“测试全绿”等检查、选择题有中文检查，并行会冲突）。这是有意的取舍（U6）：devflow 项目里要飞书确认就用 `/devflow:away`。`away on` 发的“离开模式已开启”通知、SessionStart 在 devflow 项目里都写明这一点；`away on` 在 devflow 项目里照样打开（整台电脑），只是提示。
2. 不是 devflow 项目、devflow 会发 → 让路。
3. 不是 devflow 项目、devflow 开着且已绑定、但飞书桥心跳过期或没连上 → devflow 自己的 hook 会去拉起它的飞书桥（最多 12 秒）。本插件先等最多 15 秒（`FEISHU_AWAY_DEVFLOW_GRACE`），期间 devflow 变成“会发”就让路；仍然不会发才兜底。避免笔记本睡醒时两边各发一张。
4. devflow 在用、选择题不是以中文为主 → 本插件不处理（devflow 的选择题 hook 不管离开模式开没开都会 deny 非中文选择题，PreToolUse 按 deny 优先合并，用户在手机上的回答会被丢掉）。
5. 只读 devflow 的文件，一个字节都不写。

### R-012 单实例和换代

- 要拉起飞书桥的一方先 `os.open(bridge.lock, O_CREAT|O_EXCL)` 写进自己的 pid 和时间，拿到才启动。锁一直留到飞书桥写出第一次心跳（飞书桥起来后自己删锁）或 15 秒过期；期间别的 hook 看到锁就只等心跳、不再拉起。多个 hook 进程同时来，只有一个拿到（测试用 8 个子进程验）。
- 过期接管：先把旧锁 `os.replace` 成 `bridge.lock.<自己的 pid>`（只有一个能改名成功），再 O_EXCL 建新锁；不会两个同时判定过期都去拉起。
- 换代：心跳里的版本比 plugin.json 旧 → 写 `stop` 文件，内容是目标 pid；飞书桥只认写给自己 pid 的 stop（不会误停刚起来的新版）。旧的退出后删锁，再按上面拉起新版。
- 飞书桥启动时看 `bridge.json`：别的 pid 心跳新鲜且版本不比自己旧 → 自己退出。
- 心跳每轮（1 秒）写一次，“新鲜”窗口默认 20 秒（测试里 4 秒），不会被误判不在。
- 飞书桥每轮看自己的脚本文件还在不在，不在（插件卸载、旧缓存被清）就退出（R-017）。
- 飞书桥每轮比对 `config.json` 的修改时间，变了就重新读：`setup` 重填 Secret、`setup --rebind` 改绑后立刻对在跑的桥生效（只认内存里的旧绑定人，改绑形同虚设）。Secret 或 App ID 变了时重连。

### away.json 的并发写

- `away.json` 只由“开 / 关”整体写（命令行 `away on/off`、飞书桥收到“离开 / 回来”），写时带一个新的 `epoch`。
- “回到电脑”不再读改写 away.json：每个项目一个文件 `here/<项目键>.json`（内容带当时的 epoch），直接覆盖写（旧 epoch 的文件被覆盖，不用 O_EXCL：旧文件还在时 O_EXCL 会失败，A 就一直发飞书）。判断时只认 epoch 和当前 away.json 一致的。开关一次 epoch 就换，旧的 here 文件自然失效（飞书桥 gc 时删）。
- 这样“用户在飞书发回来”和“prompt hook 记回到电脑”同时发生也不会把离开模式悄悄恢复；两个项目同时记 here 也不会互相覆盖。

## 安全设计（3e）

| 资产 | 威胁 | 防护 | 残余风险 | 验证 |
|---|---|---|---|---|
| 授权权（点“允许”能让 Claude 执行命令） | 别人先给机器人发消息成了绑定的人 | setup 要求可用范围只选自己；绑定后 status、setup 显示绑定人名字；`setup --rebind`（飞书桥按 config.json 修改时间重读，立即生效）；绑定后别人发消息不改绑 | 管理员把可用范围放大且用户没看 status | T-R008-1、T-R014-1 |
| 授权权 | 不是绑定的人点卡片 | `on_click` 比对 open_id，别人点只提示无权 | 无 | T-R014-1 |
| 授权权 | 旧卡片、重复点击 | `answers/` O_EXCL 只认第一次；点完卡片换成结果 | 无 | 沿用 devflow 测试 |
| App Secret | 进对话、进日志、进卡片 | 只在用户自己终端 getpass 输入；Claude 只打印命令不经手；任何输出都不含 Secret；Mac 上 config.json 每次写后 chmod 600 | Windows 依赖用户目录 ACL | T-R014-1（全程输出扫描） |
| 代码和命令内容 | 发到飞书服务器 | `mask()` 遮令牌、口令；正文截断 15 行 / 1500 字；README 写明 | 公司内飞书，接受 | T-R014-1 |
| 授权权 | 长命令被截断，用户没看到后面的危险部分就点了允许 | 截断时写明“共 N 行，中间 M 行没显示”，并显示最后 5 行；被截断的授权卡片标题加“⚠ 内容没显示全，建议回电脑看” | 用户不看提示仍点允许 | 第 5 步补单元测试 |
| 会话可用性 | hook 卡死 | 不走飞书 1 秒内返回；飞书桥拉不起 12 秒退回；断线 30 秒退回；23 小时 50 分主动退回；出错退出码 0 | 无 | T-R002-2、T-R002-3 |
| devflow 的状态 | 本插件写坏 devflow 文件 | 只读 | 无 | T-R013-1 |

hook 以用户全部权限运行：读 stdin、读写 `~/.feishu-away/`、只读 `~/.devflow/feishu/` 和 `~/.claude/plugins/installed_plugins.json`、往上找 `.git` 和 `.devflow/state.json`、启动飞书桥（同一个解释器跑本插件的 `feishu_away.py run`）。不跑别的命令。

## 实验（能用实验定的先做实验）

| # | 问题 | 做法 | 结果 | 结论 |
|---|---|---|---|---|
| E1 | hook 写 `python3` 在 Windows 上行不行 | 本机 `where python3`、`python3 --version` | 先命中 `WindowsApps\python3.exe` 占位程序，报“Python was not found”、退出码 49（后面虽有真的 python3.exe 也轮不到） | 不能只写 `python3` |
| E2 | sh 写法 `python3 x \|\| python x` 在 Git Bash 下 | 管道喂 `{"x":1}` 给测试脚本 | 占位程序失败 → `python` 接上，stdin 完整传到，退出码 0 | 可用；占位程序的报错进 stderr，退出码 0 时不影响 |
| E3 | 同一写法在 Windows PowerShell 5.1 下 | 同上 | 解析错误（5.1 不认 `\|\|`）；本机没有 pwsh | Windows 必须有 Git Bash（Claude Code 有 Git Bash 时默认用它跑 hook）；doctor 检查 |
| E4 | 多个插件同一事件的 hook 怎么跑 | 查官方 hooks 文档 | 并行；PreToolUse 多决定按 deny > defer > ask > allow；Stop、PermissionRequest 的合并没写 | R-009 用“一方整体让路” |
| E5 | AskUserQuestion 用 PreToolUse 回答 | 查文档 | 有写：allow + updatedInput 带原题和 answers，多选用逗号连 | 沿用 devflow 做法 |
| E6 | 脚本不在时 `a \|\| b` 写法的退出码（评审指出） | 管道喂 `{}` 给不存在的路径 | 退出码 2（Claude Code 当拦截） | 改成先查脚本在不在、先选解释器再 exec；新写法脚本不在时退出 0，路径带空格正常，空跑 0.26 秒 |
| E7 | `exec` 后杀掉 sh，python 会不会成孤儿 | Git Bash 起 sleeper.py，2 秒后杀 bash | python 进程一起没了 | 用 exec |

最低 Claude Code 版本：文档没写各事件的引入版本；二手资料说 PermissionRequest 2.0.45、StopFailure 2.1.78、command+args 2.1.139。doctor 按 **2.1.78** 判（本插件用 shell 写法，不依赖 args），低于时提示 `claude update`。

## 备选方案

| 方案 | 为什么没选 |
|---|---|
| hook 只写 `python`（devflow 现在的做法：command + args，不经 shell，Windows 没有 Git Bash 也能跑），Mac 同事自己建链接 | Mac 上第一个会话的 hook 就起不来，连“请运行 doctor”的提示都到不了。选中的 sh 写法的代价是**丢了“Windows 没 Git Bash 也能跑”**，所以 Git Bash 进 doctor 的 fail 项 |
| command + args 启动插件自带的小启动器（一个 `.exe` 和一个 Mac 二进制） | 要为两个平台编译、签名，杀毒软件可能拦；同事电脑上没有 Git Bash 的情况现在少见，到多了再做（见「演进」） |
| 每个事件配两条 hook（一条 python3、一条 python） | Win 上两条都能起来时会发两张卡片（并行、没法互相知道）。“起不来时报错”这一点选中的写法也有（完全没有 Python 时），所以不算理由 |
| hook 用 `node` 启动 | 同事电脑不一定有 Node；飞书桥要 Python（lark-oapi） |
| 共存靠“谁先返回” | 并行、合并规则没文档，Stop 会出现 devflow 要拦回去、本插件已发等回复卡片 |
| 一个飞书应用多人或多台共用 | 长连接不广播，点击随机送到某一台 |

## 演进

- 下一步可能：devflow 改成依赖本插件（devflow 的离开模式换成调本插件的协议），共存规则就不要了。状态文件格式（`~/.feishu-away/`）为此留着和 devflow 同一套协议。
- 想支持没有 Git Bash 的 Windows：hooks.json 加 `"shell": "powershell"` 版本做不到同一条兼容；到时改成插件自带一个很小的 `.exe` 启动器，或要求 PowerShell 7。

## 风险与未决问题

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| Windows 同事没装 Git Bash，hook 全部起不来 | 中 | 插件完全不生效，每次事件报 hook 出错 | README 前提写明；doctor 第一项查；setup 先跑 doctor |
| 桌面版等 PermissionRequest hook 时电脑上同时弹窗 | 未知 | 人在电脑前点了，飞书卡片还挂着 | 第 5 步实测；卡片在 hook 退出时自动失效 |
| 等待中在同一会话打字触发不了 UserPromptSubmit | 未知 | 只能靠卡片上「回电脑处理」或 Esc | 第 5 步实测，写进 README |
| lark-oapi 升级改了私有属性 `ws._conn` | 低 | 飞书桥状态判断错 | doctor 显示 lark 版本；锁定最低 1.5 |
| Mac 从 Dock 启动的 Claude Code，PATH 不含 Homebrew，python3 落到 `/usr/bin/python3`（没装命令行工具时会弹安装框） | 中 | hook 用的解释器没有 lark；或每次 hook 弹框 | interp.json + doctor 把 hook 实际用的解释器和装 lark 的命令写清；README 写前提；第 5 步找 Mac 同事实测 |
| Windows 用户名含中文或空格 | 低 | 路径传给 python 出错 | 已验证带空格正常；中文路径第 5 步实测 |

## 单向门清单

2026-12-12 用户在核验台确认：U1～U10 全部同意；Q1 Windows 同事要装 Git Bash（doctor 检查并给安装办法）；Q2 devflow 项目里整体让路（用 /devflow:away）；Q3 同意补锁定测试 T-R011-1 的驱动层。

**第 4 步状态机验证：跳过。** 并发写已在设计里消掉：away.json 只整体写开 / 关；回到电脑每项目一个文件 + epoch；拉起飞书桥用 O_EXCL 锁和改名接管；答案 O_EXCL 只认第一次。没有剩下的多方读改写同一文件，T-R012-1 用 8 个子进程验单实例。

| # | 决定 | 选了 | 放弃了 | 代价 | 以后还成立吗 |
|---|---|---|---|---|---|
| U1 | 插件名、命令名 | `feishu-away`；`/feishu-away:setup`、`/feishu-away:away`、`/feishu-away:doctor` | `feishu-confirm` 等 | 改名要在市场写 renames、同事习惯要改 | 成立 |
| U2 | 市场名、仓库 | 市场 `feishu-away`，仓库 `SANSTAR-SANGKEE-AI/feishu-away`（用户在需求卡口定的） | `sanstar-claude` | 公司以后别的插件要另开市场 | 成立 |
| U3 | 状态目录和文件格式 | `~/.feishu-away/`，协议沿用 devflow | 放进项目目录 | 改格式要能读旧的 | 成立；也给以后 devflow 复用留了路 |
| U4 | hook 启动方式 | sh 写法：脚本不在就退出 0；`python3 -c ""` 能跑用 python3、否则 python；exec | command + args 只写 python；自带启动器；两条 hook；node | 没 Git Bash 的 Windows 用不了（devflow 现在的写法能） | 到没 Git Bash 的同事多了再换自带启动器 |
| U5 | hook 出错时 | 一律放行（退回电脑上问），不设 onFailure: block | 出错就拦下 | 飞书这一路坏了只是退回电脑，不会漏授权 | 成立 |
| U6 | 和 devflow 共存 | devflow 在用时：devflow 项目里整体让路（devflow 离开模式没开时那些项目也不走本插件，通知里写明）；别的项目 devflow 会发就让，发不出先等 15 秒再兜底；非中文选择题让给 devflow | 并行谁先返回；devflow 项目里只让 Stop 和选择题 | devflow 项目里只能用 /devflow:away | 等 devflow 改成依赖本插件后取消 |
| U7 | 运行时依赖 | Python 3.8+；飞书桥要 lark-oapi 1.5+ | 打包成 exe | 每台要装 Python 和 lark-oapi | 成立 |
| U9 | 飞书应用的权限和事件订阅清单 | 机器人能力；权限 `im:message:send_as_bot`、`im:message.p2p_msg:readonly`、`im:message.reactions:write_only`；事件 `im.message.receive_v1`；回调 `card.action.trigger`；长连接 | 再多开权限 | 以后每加一项，所有同事都要重新找管理员审核发版 | 成立 |
| U10 | 卡片回调里的值格式 | `{"rid", "act"}` + 表单字段 `text`、`q{i}` | — | 已发出的卡片升级后还会被点，新版要认旧格式 | 成立 |
| U8 | 等待上限 | hook 23 小时 50 分主动退回（hooks.json timeout 24 小时） | 无限等 | 超过一天没点就退回电脑 | 成立 |

## 评审记录

2026-12-12 无上下文设计评审（devflow:fresh-reviewer）：21 条（严重 5、一般 10、建议 6）+ 未证实 4。处理：
- 严重 1 脚本打不开退出码 2 会变拦截：实验 E6 复现，启动写法改成先查脚本、先选解释器、exec，脚本不在退出 0。
- 严重 2 不知道 hook 实际用的解释器：加 interp.json、config 的 bridge_python，doctor 两个都查。
- 严重 3 devflow 心跳过期时两边都发：兜底前先等 15 秒看 devflow 自己拉起。
- 严重 4 改绑、重填 Secret 对在跑的飞书桥不生效：飞书桥按 config.json 修改时间重读。
- 严重 5 devflow 项目里两边都不发、“装了”的判断不对：改成看 enabledPlugins；devflow 项目整体让路保留为有意取舍（U6），通知和会话开始写明。
- 一般 1～10、建议 1～6：非中文选择题让给 devflow；ready 判定照 devflow（含 connected）；here 改成每项目一个文件 + epoch；锁的持有、接管、换代写清，stop 文件写目标 pid；心跳每秒；doctor 输出格式和全部检查项；Stop 先判断再换表情；截断提示；U9、U10；备选方案补 command + args 和自带启动器；接口清单；临时文件和 continued 清理；devflow 项目判定照 find_root、认 DEVFLOW_HOME；Secret 临时文件 0600、目录 0700。
- 未证实：exec 解决孤儿进程（实验 E7 验证）；Mac 的 PATH 和占位程序、Git Bash 启动开销（E6 测得 0.26 秒）、中文用户名路径进「风险」和第 5 步实测。


## 开工前一致性检查后的补充（2026-12-12，第 5 步开工前）

无上下文一致性检查找出 19 条（严重 4），按下面补齐，K 任务里一并做：

- **doctor 通过的定义**：`level` 为 fail 的项全部 ok → 退出码 0、写 `doctor.json`；warn 项的 `ok` 照实写，不影响通过。
- **Git Bash 的检测**（`gitbash`，仅 Windows）：依次看环境变量 `CLAUDE_CODE_GIT_BASH_PATH`、`git` 所在目录旁的 `..\bin\bash.exe`、`C:\Program Files\Git\bin\bash.exe`；有一个存在就通过。不进 `FEISHU_AWAY_DOCTOR_ASSUME`（锁定测试不改）。
- **绑定人的名字**：飞书消息事件只给 open_id，查名字要通讯录权限，U9 不加权限。飞书桥用 sender 上可选的 `user_name(open_id)`（LarkSender 调通讯录接口，没权限时返回空；测试的 FakeSender 没有这个方法就跳过）；取不到时 status 和绑定回执显示 open_id，并提示“在飞书上看是不是你本人发的那条消息”。
- **心跳和退回时间**：飞书桥每轮（1 秒）写心跳；心跳超过 `BRIDGE_FRESH`（20 秒）算不在，从“算不在”起再宽限 `BRIDGE_GRACE`（30 秒）才退回，合计约 50 秒（spec 写的“30 秒”指宽限这一段）。
- **环境变量语义**：值为空串算没设。`FEISHU_AWAY_NO_SPAWN` 非空时不拉起飞书桥（也不换代）；`FEISHU_AWAY_SPAWN_LOG` 非空时拉起只往那个文件追加一行、不真起进程；`FEISHU_AWAY_DEVFLOW_GRACE`（默认 15 秒）是 R-009 规则 3 的等待；其余见上文。
- **项目键公式**：本插件和 devflow 一样，`"p-" + sha1(os.path.normcase(str(Path(根).resolve())).encode("utf-8")).hexdigest()[:12]`。
- **版本号**：hook、命令行、飞书桥都读“脚本所在目录/../.claude-plugin/plugin.json”，不靠 `CLAUDE_PLUGIN_ROOT`（测试会去掉它、并用插件副本测换代）。
- **setup 打印的命令**：一行，`<解释器> <feishu_away.py> setup`；路径不带空格时不加引号（PowerShell、zsh 都能直接粘贴运行），带空格时加引号，并在下一行提示 PowerShell 里前面加 `& `。解释器用跑这条命令的 `sys.executable`（就是装了 lark-oapi、准备给飞书桥用的那个），同时记进 `config.json` 的 `bridge_python`。
- **status 的字样**：绑定了写“已绑定：<名字或 open_id>”；没绑定写“还没绑定”。`setup --rebind` 不进交互，只清绑定人、退出码 0。
- **devflow 在用读哪些文件**：`~/.claude/settings.json`（`CLAUDE_CONFIG_DIR` 可换）的 `enabledPlugins`、devflow 的 `feishu/config.json`、`away.json`、`bridge.json`，项目里往上找的 `.devflow/`；都只读。
- **选择题答案格式**：answers 的键是题目原文；单选值是选中的 label 原文；多选表单值是列表，用“、”连；补充说明拼在第一题答案后面“；补充：…”；`initial_option` 等于推荐项的 label 原文。
- **continued 标记**：Stop 带回飞书回复时写 `continued-<会话>`，下一次 Stop 读到就删（不论 stop_hook_active）。
- **协议和 devflow 的不同**：here 拆成每项目文件加 epoch、`bridge.lock`、stop 写目标 pid、`interp.json`——和 devflow 的文件不兼容，U3 里“同一套协议”指请求 / 答案 / 表情这几类文件的格式。
- R-006“在等的卡片失效”、R-012“关掉 Claude Code 后飞书桥照常在后台”进实测（evidence.md）。

## 任务清单

- K-01 搬 `feishu_away_remote.py`：目录、项目键、原子锁、600、时限环境变量、here 文件 + epoch、interp.json、截断提示（✅ 2026-12-12）
- K-02 `devflow_compat.py`：should_yield（✅ 2026-12-12）
- K-03 搬 `usage_limit.py`（✅ 2026-12-12）
- K-04 `feishu_away.py`：Bridge（heartbeat 删锁、按 config 修改时间重读、绑定不改、owner_name、帮助文字、多卡提示、脚本没了退出、stop 认 pid、启动时见更新的就退出）、LarkSender、命令行（setup 选项、doctor、run --fake）（✅ 2026-12-12）
- K-05 `feishu_away_hooks.py` + `hooks.json`（✅ 2026-12-12）
- K-06 三个命令文件、SKILL.md、references、README（✅ 2026-12-12）
- K-07 补 T-R011-1 驱动层（锁定测试的改动，单向门卡口一起请用户确认）（✅ 2026-12-12）
- K-08 生成 `.claude/skills/verify-feishu-away` 并跑通；真实会话实测（要用户终端登录 claude）（⏳ 要用户在终端登录 claude、建飞书应用）
