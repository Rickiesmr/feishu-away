---
group: 001-feishu-away
num: 3
order: 2.5
title: 实测证据
summary: 验收测试 98 项全过、两条 validate 过；本机真实 Git Bash 跑 hooks.json 原命令、doctor、setup 打印命令粘进 PowerShell、假飞书桥卸载自退都实测过。真飞书来回、真 Claude Code 会话、Mac 还没实测，要用户配合。
---

## 流程图

```mermaid
flowchart LR
    A["验收测试 98 项"]:::step --> B["本机真实运行<br/>Git Bash / PowerShell"]:::step --> C{"真飞书 + 真会话"}:::decide
    C -->|要用户建应用、登录 claude| D["待实测"]:::gate
```

## 怎么跑的

- 机器：Windows 11 Pro，Python 3.12.10（PATH 上 `python3` 先命中商店占位程序），Git Bash 在 `D:\Sofeware\Git`，Claude Code 2.1.337。
- 全部在临时目录里跑（测试用临时 HOME；本机实测用 `FEISHU_AWAY_HOME` 指到临时目录），没碰真实的 `~/.feishu-away`、`~/.devflow`。

## 验收测试（evidence/test-run.log）

`python tests/test_feishu_away.py`：98 项 PASS、退出码 0，用时约 2 分钟；`claude plugin validate plugins/feishu-away`、`claude plugin validate .` 都通过。覆盖 T-R001～T-R017，其中 T-R011-1 按单向门 Q3 补了驱动层：用 Git Bash 真跑 hooks.json 每条命令，三种 PATH（只有 python3 / python3 是占位程序 + python / 只有 python）都起得来；插件目录不在（路径带空格）时退出码 0。

## 本机真实运行（evidence/real-machine.log）

| # | 验什么（需求） | 做法 | 结果 |
|---|---|---|---|
| 1 | hook 在 Windows 上找得到 Python（R-011） | hooks.json 里 SessionStart 的原命令，交给本机 Git Bash `-c`，PATH 照本机 | 通过：跳过商店占位的 python3、落到 Python312；输出 doctor 提示、退出码 0；interp.json 记下解释器且 lark=true |
| 2 | 升级后旧缓存被清不会挡住会话（U5） | 同一命令，CLAUDE_PLUGIN_ROOT 指向不存在、带空格的目录 | 通过：退出码 0、无输出 |
| 3 | doctor 逐项给修复办法（R-016） | 没配置时跑 doctor | 通过：解释器、Git Bash（自己找到 D 盘的）、lark、Claude 版本都 ✅；配置、绑定、飞书桥 ❌ 各带修复命令；退出码 1 |
| 4 | Secret 只在用户自己终端输入（R-008、R-014） | `setup --print-command` 打印的那一行直接粘进 PowerShell（不加 &），stdin 喂假的 ID 和 Secret | 通过：配置写进去、退出码 0；日志里 0 处 Secret。实测时发现“路径没空格也提示加 &”的错误提示，已修 |
| 5 | 没绑定不打开离开模式（R-001） | `away on` | 通过：提示先 setup，退出码 1 |
| 6 | 卸载后飞书桥自己退出（R-017） | 插件副本 `run --fake`，status 看到在跑，删掉它的脚本 | 通过：3 秒内自己退出 |

## 实测中发现、已修的

- `devflow_compat.find_root` 照 devflow 只按 HOME 认“家目录的 .devflow”，HOME 换了时把真正的 `~/.devflow`（devflow 放本机数据的目录）当成项目，下面所有项目都整体让给 devflow。改成看目录本身（没有 state.json、有 feishu 子目录就不是项目）。
- setup 打印命令时，判断“要不要提示加 &”看的是整行（整行总有空格），改成看路径有没有加引号。

## 没有实测的（要用户配合）

| 项 | 为什么没测 | 怎么补 |
|---|---|---|
| 真飞书来回：卡片样式、点击、聊天打字、表情、长连接断线重连、绑定人名字（通讯录没权限时显示 open_id） | 要在公司飞书建应用、管理员审核 | 用户建应用后跑 `/feishu-away:setup` 和 `test`，逐条按 spec 验收标准点一遍，截图放 evidence/ |
| 真 Claude Code 会话里六个 hook 真的被触发（含桌面版 PermissionRequest 是否同时弹窗、等待中打字） | 这台电脑命令行 `claude -p` 未登录（401） | 用户在终端 `claude` 登录后，`claude --plugin-dir plugins/feishu-away` 开会话实测；`claude plugin eval` 同时补 |
| R-006 在等的卡片变“已失效”、R-012 关掉 Claude Code 后飞书桥照常在后台 | 同上（要真飞书、真会话） | 同上 |
| Mac（python3、zsh、config.json 600） | 手上没有 Mac | 找一位 Mac 同事装上跑 doctor 和测试；测试在 Mac 上会自动查 600 |
| 中文用户名路径 | 本机用户名是英文 | 风险表已列，找中文用户名同事装时顺带看 |
