---
description: 自检 feishu-away：Python、Git Bash（Windows）、飞书的包、Claude Code 版本、配置、绑定、飞书桥、和 devflow 冲不冲突，逐项给修复办法
---

下面的 `<飞书桥>` 指 `<python> "${CLAUDE_PLUGIN_ROOT}/tools/feishu_away.py"`，`<python>` 在 Mac 上是 `python3`，Windows 上是 `python`。

1. 运行 `<飞书桥> doctor`。
2. 全部通过：告诉我“feishu-away 自检通过”，还没配飞书就提醒我运行 `/feishu-away:setup`。
3. 有没过的：按输出里每项的“修复”逐条告诉我怎么做。
   - 装包（`pip install lark-oapi`）、`claude update` 这类：先问我，我同意后你来运行，用输出里写的那个解释器。
   - 要我本人做的（装 Git for Windows、在飞书开放平台操作、输入 App Secret）：列给我，不替我做。
   - 只有 ⚠️ 的项不影响使用，说明一下就行。
4. 修完再运行一次 `<飞书桥> doctor`，直到通过（通过后会话开始时不再提示自检，插件升级后会再提示一次）。
