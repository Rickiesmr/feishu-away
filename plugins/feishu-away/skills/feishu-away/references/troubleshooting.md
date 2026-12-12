# 出问题时

`<飞书桥>` 指 `<python> "${CLAUDE_PLUGIN_ROOT}/tools/feishu_away.py"`。先跑 `/feishu-away:doctor` 和 `<飞书桥> status`。

| 现象 | 查什么 |
|---|---|
| 开了离开模式还是在电脑上弹 | `status`：配置、绑定、飞书桥三样缺一样就照旧在电脑上问；这个项目是不是在“已回到电脑的项目”里；是不是 devflow 项目（那里由 devflow 发） |
| 每个事件都报 hook 出错（Windows） | 没装 Git Bash：装 Git for Windows 后重开 Claude Code |
| 飞书桥连不上 | `~/.feishu-away/bridge.log`：没装 lark-oapi（doctor 会写用哪个解释器装）、App Secret 错、事件没改长连接、应用没发版 |
| 卡片发不出去 | bridge.log 里的飞书错误码：230006 没开机器人或没发版，230013 你不在可用范围 |
| 点了按钮提示出错 | 回调没改成长连接，或没添加“卡片回传交互” |
| 没有“已读”“完成”表情 | 没开 `im:message.reactions:write_only`，或开了没重新发版 |
| 绑定的不是自己 | `<飞书桥> setup --rebind`，再在飞书上给机器人发一句话；可用范围改成只有自己 |
| 插件升级后卡片还是旧样子 | 新会话开始时会自动换掉旧版飞书桥；急的话 `<飞书桥> stop` 再 `start` |
| 和 devflow 同时装 | doctor 的“和 devflow 用的飞书应用”一项要过；devflow 项目里用 `/devflow:away` |
| 等太久 | hook 最多等 23 小时 50 分，之后退回电脑上问；飞书桥断了约 50 秒后退回 |
