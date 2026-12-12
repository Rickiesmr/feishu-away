"""额度用完（claude.ai 的 5 小时额度、每周额度）或 API 出错停下时怎么告诉用户（R-005；从 devflow 原样搬来，沿用 devflow D55）。

Claude Code 自己会在开着的会话里等额度重置、再接着做：设置 autoContinueAtUsageLimit，默认开；
桌面版每个项目还有一个 “Auto-continue when usage limits reset” 开关。本插件不另起一份定时续跑：
两份一起跑，会往同一个会话里接着写两遍。

本插件只补 Claude Code 不做的事：
- 离开模式开着时，StopFailure hook 发飞书告诉用户，否则用户在手机上只看到 Claude 没动静了；
- 自检（doctor）查这个开关有没有被设成 false。

只用标准库：hook 和 doctor 都会加载它。
"""
import json
import os
import re
from pathlib import Path

# Claude Code 额度重置后替用户投进会话的那句话。它不是用户打的字：离开模式下不能当成“用户回到电脑了”
RESUMED_HEADS = ("Your claude.ai usage limit has reset", "Your claude.ai usage is available again")

# “… · resets 12:30am (Asia/Shanghai)”、“resets at 3pm”、“resets in 2h”，取出时间那一段
RESET = re.compile(r"\bresets?\s+(?:at\s+)?((?:in\s+|on\s+)?[^·\n()|]{1,40}?)\s*(?:\(|·|\||\.\s|\.?$)", re.I | re.M)

# StopFailure 的 error 字段（官方文档列的取值）翻成用户看得懂的话
ERRORS = {
    "rate_limit": "额度用完或请求太频繁",
    "authentication_failed": "登录失效了",
    "oauth_org_not_allowed": "这个登录的组织不允许使用",
    "account_on_hold": "账号被暂停",
    "billing_error": "账单或额度出了问题",
    "invalid_request": "请求不合法",
    "model_not_found": "选的模型用不了",
    "server_error": "Anthropic 服务出错或太忙，重试几次都没成",
    "max_output_tokens": "一次要输出的内容太长",
    "cloud_credential_error": "云服务凭证出错",
}


def reset_time(message: str) -> str:
    """从 Claude Code 给的提示里取出几点重置；没写就返回空。"""
    m = RESET.search(str(message or ""))
    return m.group(1).strip().rstrip(".,") if m else ""


def _settings_files(start=None):
    """会决定 autoContinueAtUsageLimit 的设置文件，优先级从高到低：项目的 settings.local.json、settings.json，再是用户的。"""
    files = []
    home = os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    cur = os.path.abspath(start) if start else ""
    while cur:
        if os.path.normcase(cur) == home:
            break  # 家目录的 .claude 是用户设置，下面单独算
        d = Path(cur) / ".claude"
        if (d / "settings.json").is_file() or (d / "settings.local.json").is_file():
            files += [d / "settings.local.json", d / "settings.json"]
            break
        parent = os.path.dirname(cur)
        cur = "" if parent == cur else parent
    files.append(Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json")
    return files


def auto_continue_off(start=None) -> str:
    """额度重置后自动接着做被关掉了：返回把它设成 false 的那个设置文件；开着（或没设、按默认开）返回空。"""
    for f in _settings_files(start):
        try:
            v = json.loads(f.read_text(encoding="utf-8-sig")).get("autoContinueAtUsageLimit")
        except (OSError, ValueError, AttributeError):
            continue
        if v is False:
            return str(f)
        if v is True:
            return ""
    return ""


def describe(error: str, message: str = "", off_in: str = ""):
    """这次停下怎么跟用户说：(状态里的一句话, 飞书卡片标题, 卡片正文)。

    error 是 rate_limit 时按额度用完说：Team 套餐里 429 几乎都是额度到了，偶尔的限流 Claude Code 会先自己重试。
    万一是限流、不会自己接着做，卡片上写了到点没动静就回电脑发“继续”。"""
    error = str(error or "unknown")
    when = reset_time(message)
    at = f"（{when} 重置）" if when else ""
    if error == "rate_limit":
        if off_in:
            said = f"额度用完停下了{at}；自动接着做被关了，额度重置后要发一句“继续”"
            body = (f"Claude 用完了额度，这一轮停下了{at}。\n"
                    f"额度重置后自动接着做被关掉了（{off_in} 里 autoContinueAtUsageLimit 是 false），"
                    "所以要你回电脑发一句“继续”，它从进度记录接着做。")
        else:
            said = f"额度用完停下了{at}，重置后 Claude Code 会自己接着做"
            body = (f"Claude 用完了额度，这一轮停下了{at}。额度重置后，Claude Code 会在这个会话里自己接着做，不用管。\n"
                    "要它到点接着做：电脑别睡眠、别合盖，这个会话别关，Claude Code 别重启（重启了就不会自己接着做）。\n"
                    "到点还没动静，回电脑发一句“继续”。")
        return said, "Claude 额度用完，先停下了", body
    why = ERRORS.get(error, f"出错（{error}）")
    detail = str(message or "").strip()
    said = f"出错停下了：{why}，不会自己接着做"
    body = (f"Claude 这一轮出错停下了：{why}。Claude Code 不会自己接着做，回电脑看一下，处理好后发一句“继续”。"
            + (f"\n\n原话：{detail[:300]}" if detail else ""))
    return said, "Claude 出错停下了", body
