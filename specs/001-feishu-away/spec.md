---
group: 001-feishu-away
num: 1
order: 1
title: 需求说明
summary: 把 devflow 的飞书“离开模式”抽成独立插件 feishu-away，公司同事装上后，不在电脑前时 Claude Code 要确认的事发到自己的飞书上点。
类型: 新需求
规模: 中
卡口: 需求（分流判断、背景、需求、不做什么一起确认）
---

## 流程图

```mermaid
flowchart TD
    A["同事装好插件"]:::start --> B["首次会话提示跑 doctor 自检"]:::step
    B --> C{"自检全过？"}:::decide
    C -->|没过| D["按 doctor 给的办法补：装 python / lark-oapi、跑 setup 向导"]:::branch
    C -->|过了| E["出门前 /feishu-away:away 或飞书发“离开”"]:::step
    E --> F{"Claude 要人确认"}:::decide
    F -->|授权 / 选择题 / 停下等回复| G["发飞书卡片，原地等"]:::step
    G --> H{"手机上点了什么"}:::decide
    H -->|允许 / 答案 / 回复| I["Claude 接着做，回复加已读→完成表情"]:::step
    H -->|回电脑处理| J["这个项目改回电脑上问"]:::branch
    F -->|额度用完 / 出错| K["只发通知，不等"]:::branch
```

## 背景

**用自己的话复述：** devflow 里有一套“离开模式”：人不在电脑前时，Claude Code 的授权弹窗、选择题、一轮结束后的“等你回复”都改发成飞书卡片，Claude 原地停住，用户在手机上点了它就接着做。它在 Rickie 本机已跑通，但和 devflow 的卡口、核验台、activity 记录写在一起，同事不装整套 devflow 用不了。这次把它抽成一个只做这件事的插件，给公司里用 Claude Code 的同事装。

**质疑前提：**
- 问题真实吗：真实。Claude Code 一碰到授权或提问就停，人一走活就停；Rickie 自己天天在用（D41～D45、D55 都是用出来的）。
- 现在怎么解决：同事要么守在电脑前，要么用 `--dangerously-skip-permissions` 放开权限（不安全），要么用 Remote Control 在手机上开网页接管（要一直盯着，收不到推送式的“点一下就行”）。
- 有没有更简单的：Claude Code 自带的通知 hook 只能“提醒”，不能“在手机上答复并让 Claude 接着做”；飞书官方没有这种集成。所以值得做，但只抽现有代码，不加新能力。

**倒推稿：**
- 给谁用：公司内部用 Claude Code 的同事（Windows 和 Mac 都有），中文用户，各自有公司飞书账号。
- 痛点：人离开电脑，Claude 卡在授权或提问上空等。
- 上线那天怎么介绍：“装上 feishu-away，跑一遍 doctor 和 setup，出门前发一句 /feishu-away:away，Claude 要你点的事都会发到你飞书上，点一下它就接着干。”
- 怎么算成功（定性为主）：同事按 README 从安装到点通测试卡片不超过 15 分钟（不含等管理员审核，Rickie 找一位同事实测计时）；上线一个月后问一遍装了的同事用没用过、卡在哪。插件在本机 `stats.json` 记发出的卡片数和点击数，`status` 会显示，同事截图回报即可，不做集中收集。
- 不做什么：见下方「不做什么」。

**磨尖后的需求：** 不是复制文件，而是把“本机文件协议 / 飞书桥 / hook 适配层”三层边界钉死，让一台没装 devflow、可能只有 python3 的干净电脑，按 doctor + setup 向导 15 分钟内配通。证据：迁移过来的场景测试全过；`claude plugin validate` 通过；在没装 devflow 的临时配置里用 `--plugin-dir` 实测授权、选择题、停下等回复三条路；真飞书上收到卡片并点通；在装着 devflow 的本机上同一件事只收到一张卡片。能用实验定的（Mac/Windows 怎么启动 python、和 devflow 并行时谁发）先做实验再定。

**分流判断：** 新需求 ／ 中（带 hook 和常驻脚本，读写本机状态文件）／ 形态 Skill/插件（`profile: skill`）。走 1 需求【卡口】→ S4 插件约定、S5 骨架 → 2 场景测试 + 评测 → 3 文件拆分、命令与状态文件、hook 安全 + 无上下文设计评审【卡口：单向门】→ 5 实现与真实会话实测 → 6 精简 → 7 审查 → 8 改动说明【卡口：上线】→ 9 发版。没有系统层、原型、数据库。

**已查到（源代码 `Pr_RequirementsBreakdown/devflow/plugins/devflow`，无上下文评审核对过）：**
- `tools/feishu/devflow_remote.py`（480 行，标准库）：本机文件协议，目录 `~/.devflow/feishu/`（`DEVFLOW_HOME` 可换）；读 `plugin.json` 拿版本号给飞书桥换代；`ensure_bridge()` 拉起飞书桥最多等 12 秒；等卡片时飞书桥心跳断 30 秒（`BRIDGE_GRACE`）退回电脑；单实例靠 15 秒的 `starting` 标记，不是原子锁。
- `tools/feishu/devflow_feishu.py`（719 行，要 lark-oapi）：飞书桥和命令行 `setup / status / start / stop / away / test / run`；`project_label` 认 `.devflow/state.json`；绑定 = 第一个给机器人发消息的人。
- `tools/usage_limit.py`：额度用完时的说明、几点重置、读 `autoContinueAtUsageLimit`，R-005 和 doctor 要用，一起迁移。
- `hooks/devflow_hooks.py` 里离开模式相关的函数：`ask_remote`、`waiting_on_phone`、`permission`、`question`、`remote_reply`、`stop`（含 `continued-<会话>` 标记）、`stop_failure`、`prompt`、`typed_by_user`、`mostly_chinese`、`last_text`、`last_words`、`asks_user`、`wakes_itself`、`failure_text`、`away_note`、`where_of`、`project_name`。和核验台（`review_wait_task`、`review_waiting`）、activity（`record_activity`）、卡口（`ask`）缠在一起的部分去掉。完整拆分清单以第 3 步 design.md 为准。
- `devflow/tests/test_feishu.py`（不在 plugins 下）：91 项全过，需 `PYTHONIOENCODING=utf-8`（中文 Windows 控制台下打印 ✅ 会崩）。

## 功能设计

插件 `feishu-away`，组件：

| 组件 | 用户怎么用 | 做什么 |
|---|---|---|
| `/feishu-away:doctor` | 装好后第一次、出问题时 | 逐项自检，没过的给一句修复办法 |
| `/feishu-away:setup` | 每台电脑一次 | 带着建飞书应用、打印一条可直接复制的终端命令让用户自己填密钥、启动飞书桥、绑定、发测试卡片 |
| `/feishu-away:away [要接着做的事 \| 关]` | 出门前 / 回来 | 开、关离开模式 |
| skill `feishu-away` | Claude 自动读 | 离开模式下 Claude 该怎么做（照常干活、问题写在最后、被拒绝不绕路）；配置和排错说明放 references |
| hooks | 自动 | SessionStart（拉起飞书桥、首次提示 doctor）、PermissionRequest、PreToolUse(AskUserQuestion)、Stop、StopFailure、UserPromptSubmit |
| 飞书上的文字指令 | 手机上 | “离开”“回来”“状态” |

**项目**：本插件里“项目”= 会话目录往上找到的 git 根，没有 git 就是会话目录本身（devflow 用 devflow 项目根，本插件不依赖 devflow）。卡片上的项目名、“回到电脑”都按它算。

角色：只有一种，“绑定的人”。别人点卡片无效。

## 需求

| 编号 | 描述 | 优先级 | 验收标准（给定…当…那么…） | 并发 | 依赖 |
|---|---|---|---|---|---|
| R-001 | 离开模式开关 | 必须 | 给定已配好并绑定，当运行 `/feishu-away:away`，那么飞书收到标题“离开模式已开启”、项目栏是项目名的通知；当 `/feishu-away:away 关` 或飞书发“回来”，那么所有项目回到电脑上问；没配好或没绑定时不打开，告诉用户先 setup | 有（重开会清空 here） | R-008 |
| R-002 | 授权转飞书 | 必须 | 给定离开模式对这个项目开着，当 Claude Code 要弹授权窗，那么飞书收到授权卡片（允许 / 拒绝可写原因 / 回电脑处理）；点允许 Claude 接着做，点拒绝 Claude 收到原因且被告知不要绕过 | 有 | R-001 |
| R-003 | 选择题转飞书 | 必须 | 给定离开模式对这个项目开着，当 Claude 调 AskUserQuestion，那么飞书收到每题一个下拉框（默认推荐项，多选题可多选）加补充框的卡片，提交后答案填回题目，电脑上不弹 | 无 | R-001 |
| R-004 | 停下等回复 | 必须 | 给定离开模式对这个项目开着，当 Claude 一轮结束，那么飞书收到它最后那段话和「发送 / 按你推荐的做 / 结束对话 / 回电脑处理」；回复后 Claude 带着这句话接着做；Claude 在等后台子代理时不发 | 有（多个会话同时等） | R-001 |
| R-005 | 额度用完、出错通知 | 应该 | 给定离开模式开着，当一轮因额度用完或 API 出错结束，那么飞书收到一张只看不点的通知，写明原因和（额度时）几点重置 | 无 | R-001 |
| R-006 | 按项目回到电脑 | 必须 | 给定离开模式开着，当用户在项目 A 的会话里打字发消息，或在 A 的卡片上点「回电脑处理」，那么只有 A 改回电脑上问，A 在等的卡片变“已失效”，项目 B 照旧发飞书；`/feishu-away:away` 命令本身和代投消息不算 | 有 | R-001 |
| R-007 | 表情回执 | 应该 | 给定用户在飞书上给 Claude 写了话（聊天打字时加在那条消息上；卡片上「发送」「按你推荐的做」时加在那张卡片上），那么先加“已读”，Claude 这一轮正常结束后换成“完成”；被检查拦回去接着做的不算结束 | 有（按会话记） | R-004 |
| R-008 | 配置向导 | 必须 | 给定一台新电脑，当运行 `/feishu-away:setup`，那么按步骤带用户建公司飞书自建应用、**可用范围只选自己**、开权限、在自己终端里运行打印出的命令输入 App Secret（不进对话）、启动飞书桥、改长连接、发版（公司飞书要管理员审核：向导给出一段可直接发给管理员的申请说明）、绑定（显示绑定人的名字让用户确认）、发测试卡片并点通 | 无 | R-016 |
| R-009 | 和 devflow 共存 | 必须 | 给定本机同时装了 devflow，当同一件事发生，那么同一件事只发一张卡片、不出现“devflow 要拦回去但本插件已发了等回复卡片”的情况；两个插件必须用不同的飞书应用，doctor 发现 app_id 相同时报错 | 有 | — |
| R-010 | 中文开关（有意的行为改动） | 可以 | 给定 `config.json` 的 `chinese_only` 为 true（默认 false，setup 时问一句），当离开模式下选择题或停下时最后那段话不是以中文为主，那么拦一次让 Claude 用中文重写；为 false 时电脑上、飞书上都不拦 | 无 | — |
| R-011 | Windows 和 Mac 都能跑 | 必须 | 给定 Windows（只有 `python`）或 Mac（只有 `python3`），当任一 hook 触发，那么都能启动；没有 Python 时会话照常能用（实测记录 Claude Code 的表现）；doctor 检查“hook 实际用的那个解释器”能 import lark_oapi，不能时给出用这个解释器装的命令 | 无 | — |
| R-012 | 飞书桥自动拉起、换代、单实例 | 必须 | 给定配置好了，当会话开始或要发卡片时飞书桥没在跑或比插件旧，那么自动拉起新版；多个 hook 同时触发也只起一个飞书桥；关掉 Claude Code 后飞书桥照常在后台 | 有 | — |
| R-013 | 独立配置目录 | 必须 | 本插件只读写 `~/.feishu-away/`（环境变量 `FEISHU_AWAY_HOME` 可换，测试用），不写用户项目，不写 `~/.devflow/`；只读 devflow 的文件做 R-009 判断 | 无 | — |
| R-014 | 安全与出错退回 | 必须 | App Secret 只在终端输入、只存 `config.json`，任何时候写完它（含绑定后）在 Mac 上都是 600 权限、不进仓库不进对话；只有绑定的人能点；卡片正文发出前遮掉令牌和口令；飞书这一路出任何错（hook 异常、飞书桥中途挂掉、发送失败、没装 lark-oapi、Secret 错）都退回电脑上问，不卡住会话 | 无 | — |
| R-015 | 安装与更新 | 必须 | 给定公司 GitHub 组织 SANSTAR-SANGKEE-AI 下的仓库 feishu-away，当同事运行 `/plugin marketplace add SANSTAR-SANGKEE-AI/feishu-away` 和 `/plugin install feishu-away@feishu-away`，那么能装上；README 写明在 `/plugin` → Marketplaces 里打开自动更新；发新版后重启 Claude Code，`/plugin` 显示新版本号、飞书桥心跳版本也换成新版 | 无 | — |
| R-016 | 首次自检 doctor | 必须 | 给定刚装好插件，当会话开始且 `~/.feishu-away/doctor.json` 里没有“这个插件版本已通过”的记录，那么提示一次“先运行 /feishu-away:doctor”；doctor 全过后写入记录、不再提示；插件升级后重新提示一次；doctor 逐项检查并对没过的给修复命令 | 无 | — |
| R-017 | 卸载 | 应该 | 给定要卸载，当按 README 运行 `/feishu-away:away 关` → 飞书桥 stop → 删 `~/.feishu-away/` → `/plugin uninstall`，那么后台不再有飞书桥、本机不留 Secret；飞书桥发现自己的脚本文件没了就自己退出 | 无 | — |

**补充说明：**

- **R-002 / R-003 / R-004 的等待和超时**：
  - 离开模式关、没配置、没绑定时，hook 1 秒内返回，不拖慢平时使用。
  - 开着但飞书桥没在跑：拉起最多等 12 秒，拉不起退回电脑上问。
  - 等卡片期间飞书桥挂了：心跳断 30 秒后退回电脑上问，卡片变“已失效”。
  - hook 自己在 23 小时 50 分时主动退回电脑上问并把卡片改成“已失效”，不等 Claude Code 在 24 小时（hooks.json timeout 86400）时硬杀。
  - 只认第一次点击，点完卡片换成结果。
- **R-004 聊天里打字**：恰好一张“等回复”卡片在等时等同「发送」；两张以上时机器人回“有几处在等你回复，请在对应的卡片里写”；没有在等的时回帮助文字（离开 / 回来 / 状态）。Stop hook 看 `stop_hook_active`，被飞书回复拦回去接着做的那次不算“已经拦过”，中文重写同一轮最多拦一次。
- **R-006**：认“代投消息”的开头沿用 devflow 的 `MACHINE_PROMPT_HEADS`（别的会话、子代理、task-notification、side-sessions-event、ci-monitor-event、autonomous-loop、额度重置后的自动接着做）；认不出的一律当用户发的（宁可少发飞书，也不把电脑前的人晾着）。`/feishu-away:away` 命令文件里埋 `feishu-away-cmd` 标记，hook 看到就不算回到电脑。
- **R-009 判断规则**：已在 design.md「和 devflow 共存」定稿（devflow 在用时：devflow 项目整体让路；别的项目 devflow 会发就让，发不出先等 15 秒再兜底；非中文选择题让给 devflow）。
- **R-011**：启动方式已在 design.md 定稿（实验 E1～E7）：sh 写法先选解释器再 exec，Windows 需要 Git Bash（doctor 查）。
- **R-014**：命令内容、改动的前十几行仍会发到飞书服务器，README 和 setup 里写明。
- **R-016 doctor 检查项**：
  1. Python 3.8+，以及 hook 实际用的解释器；
  2. 这个解释器里 `lark-oapi` 1.5 以上；
  3. Claude Code 版本支持 PermissionRequest、StopFailure、`last_assistant_message`（最低版本号第 3 步查 changelog 定）；
  4. `config.json` 有没有、权限对不对；
  5. 绑定了没有、绑定人是谁；
  6. 飞书桥在跑并连上；
  7. 表情权限：读飞书桥心跳里的 `react_error`，没有记录时提示用户跑一次 test 实测；
  8. 装了 devflow 时，两边 app_id 不能相同；
  9. Claude Code 的“额度用完后自动接着做”开着没有。
- **度量**：`stats.json` 里发出的卡片数、点击数，`status` 显示；同事反馈 doctor 一次过的比例。

**不做什么：**
- devflow 的核验台、卡口、activity 记录、skill 强制、紧急 / 自动化模式。
- 多语言（只中文）。
- 一个飞书应用多台电脑或多个插件共用（长连接不广播，做不到）；不做公网 webhook 回调方式。
- 钉钉、企业微信、Slack。
- 这次不改 devflow 去复用本插件（以后可以让 devflow 依赖它，另开需求）。
- 不替同事在飞书开放平台点按钮、不代填 Secret。
- 不做卡片统计的集中收集。

**已定（2026-12-12 需求卡口）：**
- 仓库：`SANSTAR-SANGKEE-AI/feishu-away`（公司 GitHub 组织 https://github.com/SANSTAR-SANGKEE-AI）。
- 市场名：`feishu-away`；安装命令 `/plugin marketplace add SANSTAR-SANGKEE-AI/feishu-away`、`/plugin install feishu-away@feishu-away`。
- 飞书管理员审核：每个同事自己申请。所以 setup 向导和 README 要写清申请时说什么、要勾哪些能力和权限（机器人能力、三个权限、可用范围只选自己），同事照着发给管理员。

**待确认问题：** 无。

**第 5 步要实测的未证实点：**
- PermissionRequest hook 等飞书时，桌面版电脑上会不会同时弹授权框。
- hook 等待时在同一个会话里打字，UserPromptSubmit 会不会等 hook 结束才触发（会的话“回到电脑”要靠 Esc 或卡片上的「回电脑处理」，写进 README）。
- 插件自动升级、旧缓存目录被清理后，正在跑的旧飞书桥会不会出错（R-017 的“脚本没了就退出”顺带解决）。

## 测试计划

| 测试编号 | 对应需求 | 用例（业务语言） | 类型 |
|---|---|---|---|
| T-R001-1 | R-001 | away on 发通知（标题、项目栏）；away off / 飞书“回来”全部关、清空 here；没配置时不打开 | 验收 |
| T-R002-1 | R-002 | 离开模式开 + 假飞书桥点允许 → PermissionRequest 输出 allow；点拒绝 → deny 带原因；点回电脑 → 不输出 | 验收 |
| T-R002-2 | R-002 | 离开模式关 / 没配置 / 没绑定 → 不输出，1 秒内返回；飞书桥拉不起 → 12 秒内退回 | 验收 |
| T-R002-3 | R-002、R-014 | 等卡片时飞书桥心跳断 → 30 秒后退回、卡片失效；发送失败 → 退回；hook 等到 23 小时 50 分（用缩短的测试时限）→ 主动退回 | 验收 |
| T-R003-1 | R-003 | 选择题 → updatedInput.answers 填好，多选、补充框都对 | 验收 |
| T-R004-1 | R-004 | Stop → 回复卡片；回复后 block 带回话；结束对话 → 放行；有后台子代理 → 不发 | 验收 |
| T-R004-2 | R-004 | 聊天打字：一张在等 → 当作发送；两张 → 提示去卡片里写；没有 → 帮助文字 | 验收 |
| T-R005-1 | R-005 | StopFailure rate_limit → 发通知不等，写几点重置 | 验收 |
| T-R006-1 | R-006 | 项目 A 打字 → A 进 here，B 照旧；代投消息不算；`/feishu-away:away` 本身不算；A 的子目录会话算同一项目 | 验收 |
| T-R007-1 | R-007 | 回复加“已读”，正常结束后“完成”；被拦回去的不算完成；卡片按钮的表情加在卡片上 | 验收 |
| T-R008-1 | R-008、R-014 | setup 打印的命令在 PowerShell 和 zsh 下能直接运行；绑定后 status 显示绑定人；可重新绑定 | 验收 |
| T-R009-1 | R-009 | 假 devflow：devflow 项目里四个 hook 都让路；非 devflow 项目 devflow 能发 → 让路；devflow 开着但心跳过期 → 本插件发；app_id 相同 → doctor 报错 | 验收 |
| T-R010-1 | R-010 | `chinese_only` true：英文选择题退回、英文结束语拦一次；false：电脑上飞书上都照发 | 验收 |
| T-R011-1 | R-011 | 第 3 步定下的启动方式在只有 python3 / 只有 python 的环境下都能跑起 hook | 验收 |
| T-R012-1 | R-012 | 心跳版本旧 → 让旧桥退出拉起新版；新版不被旧版换掉；多个 hook 同时触发只起一个飞书桥 | 验收 |
| T-R013-1 | R-013 | HOME / USERPROFILE 指到临时目录跑全部场景后，临时 HOME 下没有 `.devflow`，项目目录没被写 | 验收 |
| T-R014-1 | R-014 | mask 遮令牌；非绑定的人点无效；hook 抛异常时退回电脑；绑定后 config.json 仍是 600（非 Windows） | 权限 |
| T-R016-1 | R-016 | 首次会话带 doctor 提示；doctor 过了不再提示；升级后再提示一次；各项缺失时输出修复办法 | 验收 |
| T-R017-1 | R-017 | 删掉飞书桥脚本后它自己退出 | 验收 |
| E-触发 | skill | 正反说法触发评测（见下） | 评测 |

**触发说法（skill `feishu-away` 的 description 据此写，第 2 步变成触发评测）：**
- 该触发：“我要出门了，有事飞书找我”“帮我配一下飞书确认”“开离开模式”“飞书上怎么没收到卡片”“我想在手机上批准 Claude 的授权”“飞书卡片点了没反应”“feishu-away 怎么装”。
- 不该触发：“给飞书群发一条消息”“写一个飞书机器人”“用飞书 API 读多维表格”“配置钉钉通知”“把飞书文档导出成 PDF”“开 devflow 的离开模式”（归 devflow）。
- 抢触发：本机 devflow 有 `/devflow:away`、`/devflow:feishu` 和 devflow skill 的离开模式一节；本插件 description 只写“feishu-away 插件的离开模式”，提到 devflow 的说法让给 devflow。

一条命令跑全部测试：`python tests/test_feishu_away.py`（脚本自己把输出设成 UTF-8）。2026-12-12 写完：21 节全红、红在“还没实现”，已锁定。T-R011-1 的驱动层（只有 python3 / 只有 python 的环境实跑）等第 3 步定启动方式后补，补之前故意红。

测试评审（devflow:fresh-reviewer，2026-12-12）：26 条，重写测试全部处理——凡断言“不输出 / 放行”的同时断言用时远小于等待上限且没多发卡片；固定 sleep 改成等条件；默认等待上限调到 30 秒、只在测上限那条调小；单实例改成 8 个子进程；doctor 环境项用 `FEISHU_AWAY_DOCTOR_ASSUME` 注入、按 `doctor --json` 的单项断言；补了回电脑处理按项目、away off、here 清空、无 git 目录、表情加在哪、被拦回去不算完成、陌生人改绑定、setup 打印命令实跑、Secret 全程不外泄、StopFailure 让路、devflow 没绑定兜底等用例；驱动层名字集中成常量。

## 追溯表

| 需求 | 验收标准 | 模块 | 测试 | 状态 |
|---|---|---|---|---|
| R-001 | 开关与通知 | 飞书桥命令行、away 命令 | T-R001-1 | 已实现（测试通过；真飞书待实测） |
| R-002 | 授权转飞书 | hook permission | T-R002-1、T-R002-2、T-R002-3 | 已实现（测试通过；真飞书待实测） |
| R-003 | 选择题转飞书 | hook question | T-R003-1 | 已实现（测试通过；真飞书待实测） |
| R-004 | 停下等回复 | hook stop、飞书桥 | T-R004-1、T-R004-2 | 已实现（测试通过；真飞书待实测） |
| R-005 | 出错通知 | hook stop-failure、usage_limit | T-R005-1 | 已实现（测试通过；真飞书待实测） |
| R-006 | 按项目回到电脑 | hook prompt、协议 | T-R006-1 | 已实现（测试通过；真飞书待实测） |
| R-007 | 表情回执 | 飞书桥、hook stop | T-R007-1 | 已实现（测试通过；真飞书待实测） |
| R-008 | 配置向导 | setup 命令、飞书桥 setup/test | T-R008-1、真实会话实测 | 已实现（测试通过；真飞书待实测） |
| R-009 | 和 devflow 共存 | 协议 | T-R009-1 | 已实现（测试通过；真飞书待实测） |
| R-010 | 中文开关 | hook question、stop | T-R010-1 | 已实现（测试通过；真飞书待实测） |
| R-011 | Win + Mac | hooks.json 启动方式 | T-R011-1 | 已实现（测试通过；真飞书待实测） |
| R-012 | 自动拉起、换代、单实例 | 协议 | T-R012-1 | 已实现（测试通过；真飞书待实测） |
| R-013 | 独立配置目录 | 协议 | T-R013-1 | 已实现（测试通过；真飞书待实测） |
| R-014 | 安全与出错退回 | 协议、飞书桥 | T-R014-1、T-R002-3 | 已实现（测试通过；真飞书待实测） |
| R-015 | 安装与更新 | marketplace.json、README | 真实安装实测 | 已实现（测试通过；真飞书待实测） |
| R-016 | 首次自检 | doctor 命令、hook session-start | T-R016-1 | 已实现（测试通过；真飞书待实测） |
| R-017 | 卸载 | 飞书桥、README | T-R017-1 | 已实现（测试通过；真飞书待实测） |

## 评审记录

- 2026-12-12 无上下文评审（devflow:fresh-reviewer）：29 条（严重 6、一般 17、小 6）加 4 条未证实。全部改进文档：等待时限分情况写清、R-009 改成按 devflow 项目让路并兜底、R-008 加“可用范围只选自己”和绑定人确认、R-014 写明绑定后仍 600、补 usage_limit.py、定义“项目”为 git 根、补 R-017 卸载、R-016 写清通过记录和升级后重提、R-010 标成有意的行为改动并写明配置键。未证实的 4 条放进「第 5 步要实测的未证实点」，单实例竞态改成第 3 步设计原子锁。

## 待复核
