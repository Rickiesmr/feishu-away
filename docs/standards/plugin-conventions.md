---
group: standards
num: 1
title: 插件约定
summary: feishu-away 仓库里写插件、hook、脚本和测试的规矩；能自动检查的都放进测试和 validate。
---

## 目录

- 市场根：`.claude-plugin/marketplace.json`（市场名 `feishu-away`，单向门）。
- 插件：`plugins/feishu-away/`，`.claude-plugin/` 里只放 `plugin.json`；`skills/`、`commands/`、`hooks/`、`tools/` 放插件根。
- 版本号只写在 `plugin.json` 一处，每次发版加一（`marketplace.json` 不写版本，避免两处不一致）。
- 测试：`tests/`；评测：`evals/`（`evals/results/` 不提交）。

## hook 与脚本

- hook 在 `hooks.json` 里用 sh 写法（design.md U4，用户 2026-12-12 单向门确认）：脚本不在就退出 0；`python3 -c ""` 能跑用 python3，否则 python；`exec` 启动。Windows 要 Git Bash（doctor 查）。不用 `a || b`（脚本出错会再跑一遍、退出码 2 会被当成拦截）。
- hook 只用标准库；用到 `lark-oapi` 的代码只在常驻飞书桥里。
- **边界纪律**（principle-boundary-discipline）：hook 从 stdin 读的事件 JSON、`config.json`、`away.json`、飞书回调都是外部数据，在入口各解析一次成固定结构（缺字段给默认值），之后的函数只信这个结构，不再层层 `.get()` 兜底；判断“发不发飞书、发什么卡片”的逻辑写成纯函数，hook 入口只负责读输入、调纯函数、写输出。
- **非法状态写不出来**（principle-type-system-discipline）：请求种类只有 `permission / question / reply / notice` 四种，用 `Literal` 和 `dataclass` 写死；按钮的 `act` 同理。状态文件的格式以 design.md 3d 为准，代码里的结构从那里抄，不另起一套。
- 飞书这一路出任何错都退回电脑上问：hook 入口统一 `try/except`，错误写 stderr，不输出决定，退出码 0（Claude Code 照常弹窗）。
- 不写用户项目，只写 `~/.feishu-away/`（`FEISHU_AWAY_HOME` 可换）。

## 把教训变成检查（principle-encode-lessons-in-structure）

- 每条在 devflow 里踩过的坑（中文控制台打印崩、config 权限丢、两个飞书桥抢应用、命令本身被算成回到电脑）都写成 `tests/` 里的场景测试，不只写进文档。
- `test_cmd` = `python tests/test_feishu_away.py` + `claude plugin validate plugins/feishu-away` + `claude plugin validate .`，几秒内跑完、不花钱；`claude plugin eval` 不进 `test_cmd`，第 5 步和发版前手动跑。
- 测试脚本开头自己把 stdout 设成 UTF-8，不依赖 `PYTHONIOENCODING`。

## 注释

- 每个文件开头写职责和对应的需求编号（R-xxx）；不直观的决定写为什么、放弃了什么。
- 从 devflow 搬来的代码保留原来解释“为什么”的注释，把决策编号（D41 等）换成本仓库的需求编号或注明“沿用 devflow Dxx”。
