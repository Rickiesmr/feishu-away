# 配置向导：在公司飞书建应用（每台电脑一次）

`<飞书桥>` 指 `<python> "${CLAUDE_PLUGIN_ROOT}/tools/feishu_away.py"`（Mac 用 python3，Windows 用 python）。

## 前提

- Python 3.8 以上；飞书的包：`<python> -m pip install lark-oapi`（1.5 以上）。
- Windows：要装 Git for Windows（Claude Code 靠里面的 Git Bash 跑插件的 hook）。
- Claude Code 2.1.78 以上（`claude update`）。
- `/feishu-away:doctor` 会逐项检查这些。

## 建飞书应用

1. 打开 https://open.feishu.cn/app ，「创建企业自建应用」，名字带上你的名字和电脑，比如“张三-feishu-away-MacBook”。
2. 「添加应用能力」→ 机器人。
3. 「权限管理」开通这三个（单向门 U9，别多开）：
   - `im:message:send_as_bot`：以应用身份发消息、更新卡片；
   - `im:message.p2p_msg:readonly`：收你发给机器人的单聊消息；
   - `im:message.reactions:write_only`：给你的消息加“已读”“完成”表情。
4. 「凭证与基础信息」里能看到 App ID 和 App Secret。**Secret 只在你自己的终端里输入**：让 Claude 运行 `<飞书桥> setup --print-command`，把打印的那一行复制到你的终端（PowerShell 或 终端.app）运行，按提示填。
5. 让 Claude 运行 `<飞书桥> start`，飞书桥连上飞书。
6. 「事件与回调」：
   - 事件配置：订阅方式选“使用长连接接收事件”，保存（要求飞书桥已经连上），添加事件“接收消息 v2.0”（`im.message.receive_v1`）；
   - 回调配置：订阅方式也选长连接，添加回调“卡片回传交互”（`card.action.trigger`）。
7. 「版本管理与发布」→ 创建版本。**可用范围只选你自己**（别人看不到这个机器人，就没法抢着绑定）→ 申请发布，等管理员审核（申请说明见下）。
8. 审核通过后，在飞书里搜这个机器人，发一句“你好”，收到“已绑定”。Claude 会把 `status` 里绑定的人给你看，确认是你本人；不是就 `<飞书桥> setup --rebind` 再发一次。
9. 让 Claude 运行 `<飞书桥> test`，在飞书上点测试卡片的「收到」：提示“飞书来回都通了”“表情回复也通了”就配好了。

**每台电脑一个应用**：飞书的长连接不广播，两台电脑连同一个应用时，点击会随机送到其中一台。装了 devflow 的电脑，本插件也要和 devflow 用不同的应用。

## 给管理员的申请说明（复制发给管理员）

> 您好，我在公司飞书开放平台建了一个企业自建应用「<应用名>」，申请发布，说明如下：
> - 用途：我用 Claude Code 写代码时人不在电脑前，它要我确认的事（是否允许执行某条命令、选择题、等我回复）发到我自己的飞书上，我在手机上点一下它再继续。只给我自己用。
> - 可用范围：只有我本人。
> - 权限：`im:message:send_as_bot`（机器人给我发卡片、更新卡片）、`im:message.p2p_msg:readonly`（读我发给机器人的单聊消息）、`im:message.reactions:write_only`（给我的消息加表情回执）。不读群聊、不读通讯录、不访问其他人的数据。
> - 事件：接收消息（`im.message.receive_v1`）、卡片回传交互（`card.action.trigger`），用长连接，不需要公网回调地址。
> - 数据：卡片里是我电脑上要确认的命令和 Claude 的回复（口令、令牌会先遮掉），只发给我本人。应用凭证只存在我电脑的用户目录里。
