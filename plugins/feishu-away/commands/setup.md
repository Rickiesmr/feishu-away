---
description: 配置 feishu-away：带你在公司飞书建自建应用、申请发版、填 App Secret、绑定手机、发测试卡片；配好后用 /feishu-away:away 开离开模式
---

带我把这台电脑的飞书确认配好。步骤、原因和给管理员的申请说明见 feishu-away skill 的 `references/setup-guide.md`。下面的 `<飞书桥>` 指 `<python> "${CLAUDE_PLUGIN_ROOT}/tools/feishu_away.py"`，`<python>` 在 Mac 上是 `python3`，Windows 上是 `python`。

1. 运行 `<飞书桥> doctor`，再运行 `<飞书桥> status`，告诉我现在到哪一步，**只做还没做的**。
   - doctor 说没装 lark-oapi：先问我，同意后用它写的命令装。
   - Windows 上 doctor 说没有 Git Bash：让我先装 Git for Windows（插件的 hook 靠它跑），装好重开 Claude Code。
2. 还没建应用：把 setup-guide.md 的「建飞书应用」几步发给我，强调**可用范围只选自己**。公司飞书发版要管理员审核：把「给管理员的申请说明」整段给我，我自己发给管理员。
3. 应用建好、我说拿到了 App ID：运行 `<飞书桥> setup --print-command`，把它打印的那一行原样给我，让我**在自己的终端里**运行并输入 App Secret。**不要让我把 Secret 贴进对话**，也不要替我运行 setup（不带参数的那个）。
4. 我说填好了：运行 `<飞书桥> start`，再让我在开放平台把「事件与回调」改成长连接（保存时要求飞书桥已经连上）、订阅事件和回调、创建版本发布（等管理员审核通过）。
5. 审核过了：让我在飞书里给机器人发一句“你好”。然后运行 `<飞书桥> status`，把“绑定的人”那一行给我看，**请我确认是不是我本人**；不是就运行 `<飞书桥> setup --rebind` 再让我重发。
6. 运行 `<飞书桥> test`（在后台跑），提醒我在飞书上点测试卡片的「收到」；它结束后告诉我结果。表情回复没通就按输出提示开权限。
7. 最后运行 `<飞书桥> doctor` 确认全过，告诉我：出门前发 `/feishu-away:away`（或在飞书上给机器人发“离开”）；回到电脑在哪个项目里给你发消息，那个项目就改回电脑上问；全部关掉发 `/feishu-away:away 关` 或在飞书上发“回来”。另一台电脑要另建一个应用。
