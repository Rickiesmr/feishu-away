<div align="center">

# feishu-away

**一个 Claude Code 插件：你不在电脑前时，授权弹窗、选择题、Claude 停下等你回复，都发成飞书卡片；你在手机上点一下，它接着做。**

从 [devflow](https://github.com/Rickiesmr/rickie-devflow) 的离开模式抽出来，单独给公司同事用：去掉了核验台和流程卡口，只留“发到飞书确认”这一件事。每人在公司飞书建自己的应用，App Secret 只在自己终端里输入。hook 只用 Python 标准库，飞书桥用 `lark-oapi` 长连接，不要公网 IP。

![Claude Code](https://img.shields.io/badge/Claude_Code-plugin-D97757?style=flat&logo=claude&logoColor=white)
![Version](https://img.shields.io/badge/feishu--away-0.1.0-555555?style=flat)
![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?style=flat&logo=python&logoColor=white)
![Feishu](https://img.shields.io/badge/飞书-自建应用-3370FF?style=flat)
![Windows](https://img.shields.io/badge/Windows-Git_Bash-0078D4?style=flat&logo=windows&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-supported-000000?style=flat&logo=apple&logoColor=white)

[概览](#-概览) · [工作原理](#-工作原理) · [快速开始](#-快速开始) · [和 devflow 一起用](#-和-devflow-一起用) · [安全](#-安全) · [开发](#-开发) · [进度](#-进度)

[English](README.md) · **简体中文**

</div>

> [!NOTE]
> **给中文团队用。** 插件用中文和使用者交流，所以命令、skill、配置向导都是中文；只有这两份 README 是中英双语。
>
> 公开仓库是 [Rickiesmr/feishu-away](https://github.com/Rickiesmr/feishu-away)，谁都能装，不用登录 GitHub。公司组织里另有一份私有副本 `SANSTAR-SANGKEE-AI/feishu-away`，内容相同。

## 📌 概览

Claude Code 跑长任务时，人一走开就会卡住：
- 要执行一条命令，弹窗等你点“允许”；
- 它拿不准，给你一道选择题；
- 这一轮做完了，停下来等你说下一步。

开了离开模式，这三种情况都发成飞书卡片，Claude 原地等你在手机上点，点了接着做。没开、没配好、飞书出任何错，一切照旧在电脑上问，不会卡住会话。

| 卡片 | 什么时候发 | 手机上能做什么 |
|---|---|---|
| **授权** | 要执行命令、改文件等需要你允许的动作 | 允许 / 拒绝（可写原因） |
| **选择题** | Claude 用选择题问你 | 点选项，多选、补充说明都行 |
| **等你回复** | Claude 这一轮停下了 | 写下一步，或点“按你推荐的做” |
| **通知** | 额度用完停下、离开模式开关 | 只看 |

几条规矩：
- 开关管整台电脑；回到电脑按项目算：在哪个项目里给 Claude 发消息，那个项目就改回电脑上问，在等的卡片失效。
- 卡片只认绑定的人、只认第一次点击，点完换成结果。
- 你写给 Claude 的话先加“已读”表情，这一轮正常结束换成“完成”。
- 飞书上给机器人发“离开”“回来”“状态”，和在电脑上用命令一样。

## ⚙ 工作原理

```
  Claude Code 会话
        │  六个 hook：SessionStart · PermissionRequest · PreToolUse(AskUserQuestion)
        │             Stop · StopFailure · UserPromptSubmit
        ▼
 ┌─ hook（每次新进程，Python 标准库）────────────────────────
 │ 离开模式开着、这个项目没回到电脑、飞书桥在 → 写请求，原地等答案
 │ 否则什么都不输出：照旧在电脑上问
 └──┬──────────────────────────────────────────────────────
    │  ~/.feishu-away/  requests/ → answers/ · away.json · here/ · bridge.json
    ▼
 ┌─ 飞书桥（常驻后台，lark-oapi 长连接）────────────────────
 │ 发卡片、收点击和聊天消息、加表情，每秒写心跳
 │ 只认绑定的人；插件卸载或升级后自己退出、被新版换掉
 └──┬──────────────────────────────────────────────────────
    ▼
  你自己公司飞书里的自建应用 → 你的手机
```

- **hook 怎么启动 Python**：`hooks.json` 用一行 sh 命令：脚本不在就退出 0（升级后旧缓存被清不挡会话），`python3` 能跑用它、否则用 `python`（避开 Windows 商店的 `python3` 占位程序），`exec` 不留孤儿进程。所以 Windows 上要装 Git for Windows。
- **等多久**：hook 最多等 23 小时 50 分；飞书桥断了宽限 30 秒还没回来就退回电脑上问。
- **一台电脑一个应用**：飞书长连接不广播，两台电脑连同一个应用，点击会随机送到其中一台。

## 🚀 快速开始

**前提**：
- Claude Code 2.1.78 以上；
- Python 3.8 以上；飞书的包 `lark-oapi`（doctor 会告诉你用哪个解释器装）；
- Windows 上要装 [Git for Windows](https://git-scm.com/download/win)。

**安装**，在 Claude Code 里：

```
/plugin marketplace add Rickiesmr/feishu-away
/plugin install feishu-away@feishu-away
```

开一个新会话，先自检，再配飞书：

```
/feishu-away:doctor      # Python、Git Bash、lark-oapi、Claude 版本、配置、绑定、飞书桥
/feishu-away:setup       # 带你建公司飞书应用、给管理员的申请说明、填 Secret、绑定、测试卡片
```

> [!IMPORTANT]
> 公司飞书的自建应用发版一般要管理员审核，向导会给你一段写好的申请说明。应用的**可用范围只选你自己**。App Secret 只在你自己的终端里输入，不要贴进对话。

**用法**：

| 命令 | 做什么 |
|---|---|
| `/feishu-away:away [接着要做的事]` | 开离开模式；后面写的话 Claude 照着接着做（如 `/feishu-away:away 继续执行`） |
| `/feishu-away:away 关` | 全部关掉，所有项目回到电脑上问 |
| `/feishu-away:doctor` | 自检，逐项给修复办法；装好、升级后会话开始时会提示跑一次 |
| `/feishu-away:setup` | 第一次配置，或换应用、重新绑定 |

**更新**：`/plugin marketplace update feishu-away`，再 `/plugin update feishu-away@feishu-away`（或在 `/plugin` 里开自动更新）。新会话开始时会换掉旧版飞书桥，并提示再跑一次自检。

**卸载**：`/plugin uninstall feishu-away@feishu-away`。后台飞书桥发现脚本没了会自己退出；配置在 `~/.feishu-away/`，不要了可以删；飞书开放平台上的应用自己去停用。

## 🤝 和 devflow 一起用

两个插件都装了，hook 会并发跑，所以一件事只由一边发：
- **devflow 项目里**（有 `.devflow/state.json`）：全部让给 devflow，用 `/devflow:away`。
- **别的项目**：devflow 的离开模式开着、能发，就让给它；devflow 开着但它的飞书桥起不来，等 15 秒后本插件自己发。
- 两边必须用**不同的飞书应用**，doctor 会检查。

## 🔒 安全

- App Secret 存在 `~/.feishu-away/config.json`，只有你能读（Mac 上 600），不进对话、不进任何仓库。
- 只有绑定的人能点卡片；绑定后 `status` 会给你看是谁，不是你本人就 `setup --rebind`。
- 卡片正文发出去前遮掉口令和令牌；命令和改动只发开头、结尾几行，截断的授权卡片标题会写“⚠ 内容没显示全，建议回电脑看”。这些内容会经过飞书的服务器。
- 飞书上被拒绝的事，Claude 不会换个办法绕过去。

## 🛠 开发

```bash
python tests/test_feishu_away.py          # 98 项验收测试，假飞书，不需要 lark-oapi，约 2 分钟
claude plugin validate .                  # 市场清单
claude plugin validate plugins/feishu-away
claude --plugin-dir plugins/feishu-away   # 不安装直接试
```

```
.claude-plugin/marketplace.json   让这个仓库能当插件市场安装
plugins/feishu-away/
├── hooks/        hooks.json（六个事件）+ feishu_away_hooks.py
├── tools/        feishu_away.py（飞书桥、命令行、doctor）· feishu_away_remote.py（本机文件协议）
│                 devflow_compat.py（让给 devflow）· usage_limit.py
├── commands/     setup · away · doctor
└── skills/feishu-away/   SKILL.md + references/（配置向导、排查）
specs/001-feishu-away/    需求、设计、实测证据
tests/test_feishu_away.py 锁定的验收测试
```

- 版本号只写在 `plugins/feishu-away/.claude-plugin/plugin.json`；不改版本号，开了自动更新的电脑也拉不到新改动。
- 中文 Windows 控制台跑测试要 `PYTHONIOENCODING=utf-8`。

## 🗺 进度

版本 **0.1.0**：代码写完，验收测试全过，Windows 本机实测过 hook 启动、doctor、setup、卸载自退。

- [x] 授权、选择题、等你回复、额度用完通知、表情回执、离开 / 回来 / 状态、按项目回到电脑
- [x] doctor 自检、配置向导和给管理员的申请说明
- [x] 和 devflow 共存不重复发卡片
- [ ] 真飞书来回实测（卡片样式、点击、聊天、表情、断线重连）
- [ ] 真 Claude Code 会话实测、`claude plugin eval`
- [ ] Mac 实测

## 📄 许可

暂未采用开源许可，保留所有权利：可以阅读和安装使用；要转发或复用代码请先联系作者。
