# Pr_AutoFeishu（feishu-away 插件）· 上下文快照
> 最后更新：2026-12-12 ｜ 更新者：Claude

## 1. 项目是什么
把 devflow（`F:\01_Project\Pr_RequirementsBreakdown`）里的飞书“离开模式”抽成独立的 Claude Code 插件 `feishu-away`，给公司内部同事用：人不在电脑前时，授权、选择题、停下等回复发到自己飞书上点。当前阶段：第 5 步实现完成（验收测试 98 项全过、两条 validate 过、本机实测记进 evidence.md）；真飞书来回、真 Claude Code 会话、Mac 待用户配合实测。

## 2. 技术栈与运行
- Claude Code 插件（skill + 斜杠命令 + hooks），Python 脚本：hook 只用标准库，飞书桥要 `lark-oapi`（1.5+）。
- 同事电脑 Windows 和 Mac 都有。
- 测试命令：`python tests/test_feishu_away.py && claude plugin validate plugins/feishu-away && claude plugin validate .`（测试已锁定；现在 98 项全过，约 2 分钟）。
- hook 启动写法（design.md U4）：sh 形式先查脚本在、`python3 -c ""` 能跑用 python3 否则 python、exec；Windows 要 Git Bash。
- 配置在每台电脑的 `~/.feishu-away/`（`FEISHU_AWAY_HOME` 可换），App Secret 只由用户在终端输入，不进仓库。

## 3. 目录结构与关键文件
- `plugins/feishu-away/`：插件。`hooks/hooks.json`（六个事件，sh 写法）、`hooks/feishu_away_hooks.py`（hook 入口，Event 解析 + 各事件处理）。
- `plugins/feishu-away/tools/`：`feishu_away_remote.py`（本机文件协议、拉起飞书桥的 O_EXCL 锁、here 文件 + epoch、截断提示）、`devflow_compat.py`（R-009 让路判定）、`feishu_away.py`（Bridge、LarkSender、命令行 setup/status/start/stop/away/test/run/doctor）、`usage_limit.py`（从 devflow 原样搬）。
- `plugins/feishu-away/commands/`（setup、away、doctor）、`skills/feishu-away/`（SKILL.md + references/setup-guide.md 含给管理员的申请说明、troubleshooting.md）、根目录 `README.md`。
- `specs/001-feishu-away/`：spec.md、design.md（单向门 U1～U10、任务 K-01～K-08）、evidence.md + evidence/（测试日志、本机实测日志）。
- `tests/test_feishu_away.py`（锁定的验收测试，FakeSender 代替飞书）；`docs/system/glossary.md`；`docs/standards/plugin-conventions.md`。
- `.devflow/state.json`（profile=skill，中规模）、`.devflow/review.json`（核验台：req → design → code → release）。

## 4. 架构与数据流
三层：hook（每次新进程、标准库）↔ 本机文件协议（`~/.feishu-away/requests|answers|sent|acks|done/`）↔ 常驻飞书桥（lark-oapi 长连接，不要公网 IP）↔ 飞书。一台电脑一个飞书应用。

## 5. 当前进度
- 已完成：第 0 步分流、第 1 步 spec.md、无上下文评审（29 条已改）、核验台建好、需求卡口通过。
- 核验台服务在 8770 端口（8765 被别的项目的旧服务占着）：`serve.py --project . --port 8770`。
- 已完成：S4 约定 `docs/standards/plugin-conventions.md`、S5 骨架（两条 validate 过）、第 2 步验收测试（经评审重写、锁定）、第 3 步 `design.md`（7 个实验、评审 21 条已改）。
- 已完成：第 5 步 K-01～K-07（插件代码、命令、skill、README、T-R011-1 驱动层）；单向门卡口 2026-12-12 通过（Git Bash、devflow 项目让路、改 T-R011-1 都按推荐）。
- 进行中：K-08 真实实测（要用户：终端登录 claude；在公司飞书建应用）。
- 下一步：第 6 步精简 → 第 7 步审查 → 第 8 步改动说明、上线（推到 SANSTAR-SANGKEE-AI/feishu-away）。
- 推迟（state.json deferred）：真飞书来回、真 Claude Code 会话 + `claude plugin eval`（这台电脑 `claude -p` 未登录 401）、verify skill、Mac 实测。

## 6. 关键决策与约定
- 仓库：公开 https://github.com/Rickiesmr/feishu-away（README 里的安装来源，remote `personal`）；公司私有副本 https://github.com/SANSTAR-SANGKEE-AI/feishu-away（remote `origin`）。两边内容相同，每次两个都推。分支 main，市场名 `feishu-away`；飞书管理员审核由每个同事自己申请（向导给申请说明）。
- 用户定：独立插件放公司 GitHub 组织；每人自建公司飞书应用；只留离开模式；只中文；Win+Mac；“一律中文”改成 `chinese_only` 开关默认关；装好后首次要跑 `/feishu-away:doctor`。
- 和 devflow 共存（R-009）：devflow 项目里全部让给 devflow；别的项目 devflow 能发就让，发不出本插件兜底；两边必须用不同飞书应用。
- “项目”= git 根，没有就是会话目录。
- 形态档案：devflow `references/profiles/skill.md`；单向门：插件名、市场名、命令名、状态文件格式、hook 出错放行还是拦下、python 依赖。

## 7. 已知问题与坑
- 源测试在中文 Windows 控制台要 `PYTHONIOENCODING=utf-8`。
- 待实测：PermissionRequest 等待时桌面版是否还弹窗；hook 等待中打字能否触发 UserPromptSubmit。
- 测试的临时目录在真实用户目录下：devflow 的 find_root 只按 HOME 认家目录，会把真 `~/.devflow` 当项目。本插件已改成看目录本身（有 feishu 子目录、没 state.json 就不是项目）。
- 这台电脑 Git Bash 在 `D:\Sofeware\Git`，不是默认位置：找 Git Bash 要按 doctor 的顺序找（环境变量 → git 旁边 → 默认位置）。
- 绑定人名字要通讯录权限（U9 没加），多数情况只显示 open_id。

## 8. 变更日志（最近 10 条，新的在上）
- 2026-12-13：建公开仓库 Rickiesmr/feishu-away，README 安装来源改成它；证据日志里本机用户名换成 <user>；许可暂写“保留所有权利”。
- 2026-12-12：建私有仓库 SANSTAR-SANGKEE-AI/feishu-away 并推送第 5 步代码；本仓库 git 身份设为 Rickiesmr（GitHub noreply 邮箱）；.gitattributes 统一 LF。
- 2026-12-12：第 5 步实现：tools/feishu_away_remote.py（文件协议）、devflow_compat.py（让路）、feishu_away.py（飞书桥+命令行+doctor）、hooks/feishu_away_hooks.py、hooks.json（sh 写法）、三个命令、skill、README；修 find_root 误认本机 ~/.devflow 为项目。
- 2026-12-12：S4/S5 骨架、第 2 步测试（锁定）、第 3 步设计与评审；发现 8765 端口被别的项目旧核验台占着，改用 8770。
- 2026-12-12：建项目，devflow 初始化，写需求 spec.md 并经无上下文评审修订，建核验台。
