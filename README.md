# feishu-away

Claude Code 插件。你不在电脑前时，Claude Code 的授权、选择题、停下等你回复，都发成飞书卡片，你在手机上点一下它接着做。回到电脑在哪个项目里打字，那个项目就改回电脑上问。

## 安装（每人、每台电脑）

前提：Python 3.8 以上；Windows 要装 [Git for Windows](https://git-scm.com/download/win)（Claude Code 用里面的 Git Bash 跑插件的 hook）；Claude Code 2.1.78 以上。

仓库是公司 GitHub 组织里的私有仓库：先请管理员把你加进 SANSTAR-SANGKEE-AI 组织，并确认这台电脑的 `git` 能访问它（终端里运行 `git ls-remote https://github.com/SANSTAR-SANGKEE-AI/feishu-away` 不报错就行；报错就先装 [GitHub CLI](https://cli.github.com/) 运行 `gh auth login`）。

在 Claude Code 里：

```
/plugin marketplace add SANSTAR-SANGKEE-AI/feishu-away
/plugin install feishu-away@feishu-away
```

装好后开一个新会话，运行 `/feishu-away:doctor` 自检，再运行 `/feishu-away:setup` 跟着步骤在公司飞书建自己的应用（要管理员审核，向导会给你一段申请说明）。

## 用法

- 出门前：`/feishu-away:away`（后面可以写接着要做的事），或在飞书上给机器人发“离开”。
- 回来：在电脑上哪个项目里给 Claude 发消息，那个项目就改回电脑上问；全部关掉发 `/feishu-away:away 关` 或在飞书上发“回来”。
- 飞书上发“状态”看有几件事在等你。

## 更新与卸载

- 更新：`/plugin marketplace update feishu-away`，然后 `/plugin update feishu-away@feishu-away`（或在 /plugin 里开自动更新）。新会话开始时会换掉旧版飞书桥，并提示再跑一次自检。
- 卸载：`/plugin uninstall feishu-away@feishu-away`。后台的飞书桥发现自己的脚本没了会自己退出。配置在 `~/.feishu-away/`，不要了可以删掉；飞书开放平台上的应用自己去停用。

## 安全

- App Secret 只在你自己的终端里输入，存在 `~/.feishu-away/config.json`（只有你能读），不进对话、不进任何仓库。
- 只有绑定的人能点卡片；应用的可用范围请只选你自己。
- 卡片正文会先遮掉口令、令牌；命令和改动的开头、结尾几行会发到飞书的服务器上。
- 飞书这一路出任何错都退回电脑上问，不会卡住会话。

## 开发

- 测试：`python tests/test_feishu_away.py && claude plugin validate plugins/feishu-away && claude plugin validate .`
- 需求、设计在 `specs/001-feishu-away/`，约定在 `docs/standards/`。
