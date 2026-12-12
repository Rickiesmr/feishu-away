"""feishu-away 的 hook 入口：Claude Code 每个事件起一个进程跑它，读 stdin 的事件 JSON，决定走不走飞书、输出决定。

需求：R-002（授权）、R-003（选择题）、R-004（停下等回复）、R-005（额度用完、出错通知）、R-006（按项目回到电脑）、
R-007（表情换“完成”）、R-009（和 devflow 共存）、R-010（中文开关）、R-012（会话开始拉起飞书桥）、R-016（首次 doctor 提示）。
设计见 design.md「hook 输入输出」。

硬规矩（U5）：飞书这一路出任何错都退回电脑上问——入口全包 try/except，错误写 stderr，不输出决定，退出码 0。
不走飞书的路（没配置、没开、没绑定）只读几个小文件，1 秒内返回。只用标准库；不写用户项目（R-013）。
hooks.json 用 sh 写法启动（先查脚本在、先选解释器再 exec，U4），所以这里不管怎么找 Python。
"""
import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import devflow_compat as dfc  # noqa: E402
import feishu_away_remote as rm  # noqa: E402

CMD_MARK = "<!-- feishu-away-cmd -->"  # /feishu-away:away 命令文件里埋的标记：发这个命令本身不算“回到电脑”
# Claude Code 代投进会话的消息也走 UserPromptSubmit（别的会话、子代理、后台任务、额度重置后的“接着做”）：
# 不是用户敲的，不说明人回到了电脑前（沿用 devflow 的列表）。认不出的照旧算用户发的：宁可少发飞书，也不把电脑前的人晾着
MACHINE_PROMPT_HEADS = ("Another Claude session sent a message", "<agent-message", "[Subagent hand-back]",
                        "<task-notification", "<side-sessions-event", "<ci-monitor-event", "<<autonomous-loop",
                        "Your claude.ai usage")


@dataclass(frozen=True)
class Event:
    """hook 入口一次解析好的事件；之后只信它（principle-boundary-discipline）。"""
    mode: str
    session_id: str = "x"
    cwd: str = ""
    tool_name: str = ""
    tool_input: dict = field(default_factory=dict)
    said: str = ""
    stop_hook_active: bool = False
    background: tuple = ()
    prompt: str = ""
    error: str = ""
    transcript: str = ""

    @property
    def root(self) -> Path:
        return rm.project_root(self.cwd)

    @property
    def key(self) -> str:
        return rm.project_key(self.root)

    @property
    def name(self) -> str:
        return self.root.name


def parse(mode: str, raw: bytes) -> Event:
    d = json.loads(raw.decode("utf-8", errors="replace")) if raw.strip() else {}
    d = d if isinstance(d, dict) else {}
    ti = d.get("tool_input")
    msg = "\n".join(str(d.get(k) or "") for k in ("last_assistant_message", "error_details")).strip() if mode == "stop-failure" \
        else str(d.get("last_assistant_message") or "")
    return Event(mode=mode, session_id=str(d.get("session_id") or "x"), cwd=str(d.get("cwd") or os.getcwd()),
                 tool_name=str(d.get("tool_name") or ""), tool_input=ti if isinstance(ti, dict) else {},
                 said=msg, stop_hook_active=bool(d.get("stop_hook_active")),
                 background=tuple(t for t in d.get("background_tasks") or [] if isinstance(t, dict)),
                 prompt=str(d.get("prompt") or ""), error=str(d.get("error") or ""),
                 transcript=str(d.get("transcript_path") or ""))


def emit(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=True))


def note(text: str) -> None:
    sys.stderr.buffer.write(f"feishu-away：{text}\n".encode("utf-8"))


# ---------- 走不走飞书 ----------

def phone_ok(ev: Event) -> bool:
    """这件事发飞书：离开模式对这个项目开着、绑定了人、不让给 devflow、飞书桥连得上。快路径在最前：没开时只读两个小文件。"""
    if not rm.wanted(ev.key):
        return False
    v = dfc.verdict(ev.cwd)
    if v == "yield" or (v == "starting" and dfc.wait_devflow(ev.cwd)):
        return False
    if not rm.ensure_bridge():
        note(rm.why_not_phone(ev.key) or "飞书桥没连上，在电脑上问")
        return False
    return True


def wait(ev: Event, rid: str):
    return rm.wait_answer(rid, key=ev.key)


# ---------- 各事件 ----------

def permission(ev: Event) -> None:
    """授权弹窗（R-002）：离开模式下改发飞书。不走飞书时不输出，电脑上照常弹窗。"""
    if ev.tool_name == "AskUserQuestion" or not phone_ok(ev):
        return  # 选择题在 PreToolUse 里单独处理
    title, body = rm.describe_tool(ev.tool_name, ev.tool_input, ev.cwd)
    rid = rm.new_request(
        "permission", title, body, project=ev.name, key=ev.key,
        fields=[{"name": "text", "type": "input", "placeholder": "说明（拒绝时写原因或该怎么做，可不填）"}],
        buttons=[{"act": "allow", "text": "允许", "style": "primary", "result": "已允许"},
                 {"act": "deny", "text": "拒绝", "style": "danger", "result": "已拒绝"},
                 {"act": "local", "text": "回电脑处理", "result": "已改回电脑上处理"}])
    a = wait(ev, rid)
    if not a or a.get("act") not in ("allow", "deny"):
        return
    decision = {"behavior": a["act"]}
    if a["act"] == "deny":
        text = a.get("text") or ""
        decision["message"] = "用户在飞书上拒绝了" + (f"：{text}" if text else "，没写原因") + "。不要换个办法绕过去；按用户说的做，或者停下来问。"
    emit({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}})


def question(ev: Event) -> None:
    """选择题（R-003）：离开模式下发飞书，用户选完把答案填回去（allow + updatedInput），题目不再在电脑上弹。"""
    qs = [q for q in ev.tool_input.get("questions") or [] if isinstance(q, dict) and q.get("question")]
    if not qs or not rm.wanted(ev.key):
        return
    words = " ".join(f"{q.get('question')} {q.get('header') or ''} " + " ".join(
        f"{o.get('label', '')} {o.get('description', '')}" for o in q.get("options") or [] if isinstance(o, dict)) for q in qs)
    chinese = rm.mostly_chinese(words)
    if not chinese and dfc.in_use():
        return  # R-009 规则 4：devflow 一律退回非中文选择题（deny 优先），这里发了用户的回答也会被丢掉
    if not phone_ok(ev):
        return
    if not chinese and rm.chinese_only():  # R-010：用户在手机上看，要中文
        emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                     "permissionDecisionReason": "feishu-away：用户要求一律用中文提问。请用中文重新提这道选择题："
                                                                 "问题、选项、说明都用中文（专有名词照原样）。"}})
        return
    body, fields = [], []
    for i, q in enumerate(qs):
        opts = [o for o in q.get("options") or [] if isinstance(o, dict) and o.get("label")]
        body.append(f"**{i + 1}. {q['question']}**")
        body += [f"- {o['label']}：{o.get('description', '')}" for o in opts]
        default = next((o["label"] for o in opts if "推荐" in o["label"] or "Recommended" in o["label"]), opts[0]["label"] if opts else "")
        fields.append({"name": f"q{i}", "type": "select", "label": f"{i + 1}. {q.get('header') or q['question']}",
                       "short": q.get("header") or f"第 {i + 1} 题", "options": [o["label"] for o in opts],
                       "default": default, "multi": bool(q.get("multiSelect"))})
    fields.append({"name": "text", "type": "input", "placeholder": "选项都不合适、或要补充，写在这里（可不填）"})
    rid = rm.new_request("question", "Claude 有问题要你选", "\n".join(body), project=ev.name, key=ev.key, fields=fields,
                         buttons=[{"act": "answer", "text": "提交", "style": "primary", "result": "已提交"},
                                  {"act": "local", "text": "回电脑处理", "result": "已改回电脑上处理"}])
    a = wait(ev, rid)
    if not a:
        return
    form, extra = a.get("form") or {}, a.get("text") or ""
    answers = {}
    for i, q in enumerate(qs):  # 键是题目原文；多选是列表，用“、”连（design.md 补充）
        v = form.get(f"q{i}")
        answers[q["question"]] = "、".join(map(str, v)) if isinstance(v, list) else str(v or "")
    if extra:
        first = qs[0]["question"]
        answers[first] = (answers[first] + "；" if answers[first] else "") + f"补充：{extra}"
    emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                 "permissionDecisionReason": "feishu-away：用户在飞书上回答了",
                                 "updatedInput": {**ev.tool_input, "answers": answers}}})


def last_text(ev: Event) -> str:
    """Claude 停下前说的最后一段话：新版 Stop hook 直接给，老版本从对话记录里找（沿用 devflow）。"""
    if ev.said:
        return ev.said
    try:
        with open(ev.transcript, encoding="utf-8") as f:
            lines = f.readlines()[-200:]
    except (OSError, TypeError):
        return ""
    for line in reversed(lines):
        try:
            m = json.loads(line).get("message") or {}
        except ValueError:
            continue
        if m.get("role") == "assistant":
            parts = m.get("content")
            text = parts if isinstance(parts, str) else "\n".join(p.get("text", "") for p in parts or [] if isinstance(p, dict))
            if text.strip():
                return text
    return ""


def wakes_itself(ev: Event) -> bool:
    """Claude 停下来是在等后台的子代理、监视器跑完（跑完会叫醒它），不是等用户。后台 shell 不算：开发服务器会一直跑。"""
    return any(t.get("type") not in (None, "shell") and str(t.get("status") or "running") in ("running", "pending")
               for t in ev.background)


def stop(ev: Event) -> None:
    """Claude 一轮结束（R-004、R-007、R-010）。顺序有讲究：先判断要不要拦回去（中文检查），确定这一轮正常结束了
    才把“已读”换成“完成”（被拦回去的那一轮不算做完，设计评审一般 7），再发等回复的卡片。"""
    marker = rm.base() / f"continued-{re.sub(r'[^\w.-]', '_', ev.session_id)[:80]}"
    active = ev.stop_hook_active
    if marker.exists():
        rm.remove(marker)
        active = False  # 被飞书回复拦回去接着做的那次停下，不算“已经拦过一次”
    if dfc.verdict(ev.cwd) == "yield" and dfc.find_root(ev.cwd):
        return  # devflow 项目：整件事让给 devflow（U6）
    if wakes_itself(ev):
        return
    said = last_text(ev)
    going = rm.wanted(ev.key)
    if going and said and not active and rm.chinese_only() and not rm.mostly_chinese(said):
        emit({"decision": "block", "reason": "用户要求一律用中文，这段话要发到飞书给用户看。把这一轮最后那段话用中文重写一遍"
                                             "（先结论和要用户定的事，一屏以内；代码、命令、专有名词照原样），然后结束这一轮。"})
        return
    rm.finish_acks(rm.session_key(ev.session_id))
    if not going or not phone_ok(ev):
        return
    rid = rm.new_request(
        "reply", "Claude 停下了，等你回复", said or "（没取到 Claude 最后说的话）", project=ev.name, key=ev.key,
        fields=[{"name": "text", "type": "input", "multiline": True, "placeholder": "写给 Claude 的话（也可以直接在聊天里发文字）"}],
        buttons=[{"act": "reply", "text": "发送", "style": "primary", "need_text": True, "result": "已发给 Claude"},
                 {"act": "go", "text": "按你推荐的做", "result": "已让 Claude 按推荐的做"},
                 {"act": "end", "text": "结束对话", "result": "已结束，Claude 不再等你回复"},
                 {"act": "local", "text": "回电脑处理", "result": "已改回电脑上处理"}],
        extra={"ack": rm.session_key(ev.session_id), "ack_acts": ["reply", "go"]})
    a = wait(ev, rid)
    if not a or a.get("act") == "end":
        return
    text = a.get("text") if a.get("act") == "reply" else "按你推荐的做，接着往下做。"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("1", encoding="utf-8")
    emit({"decision": "block", "reason": f"用户不在电脑前，在飞书上回复：{text}\n"
                                         "（离开模式开着：要用户确认的事会发到飞书，用户在手机上点。）"})


def stop_failure(ev: Event) -> None:
    """一轮因为 API 出错结束（R-005）：Claude Code 不看输出，只发一张只看不点的通知，不等。"""
    if not phone_ok(ev):
        return
    import usage_limit as ul
    _, title, body = ul.describe(ev.error, ev.said, ul.auto_continue_off(str(ev.root)))
    rm.new_request("notice", title, body, project=ev.name, notice=True, key=ev.key,
                   extra={"icon": "⏸️", "tagline": "不用点，到点它自己接着做" if ev.error == "rate_limit" else "要你回电脑看一下"})


def prompt(ev: Event) -> None:
    """用户在电脑上给 Claude 发了消息：这个项目改回电脑上问，别的项目照旧发飞书（R-006）。
    发的是 /feishu-away:away 命令本身、或 Claude Code 代投的消息时不算。"""
    text = ev.prompt
    if CMD_MARK in text or text.lstrip().startswith(MACHINE_PROMPT_HEADS):
        return
    if rm.away_on():
        rm.mark_here(ev.key, ev.name)


def session_start(ev: Event) -> None:
    """会话开始（R-012、R-016）：记下 hook 用的解释器；没过 doctor 提示一次；配好了就顺手拉起飞书桥；离开模式开着时告诉 Claude。"""
    parts = []
    try:
        rm.record_interp()
    except Exception as exc:
        note(f"记解释器失败：{exc}")
    done = rm.load(rm.base() / "doctor.json") or {}
    if done.get("version") != rm.plugin_version():
        parts.append("feishu-away 插件刚装好或刚升级，还没自检：请提醒用户先运行 /feishu-away:doctor（一次就够）。")
    if rm.config():
        try:
            rm.start_bridge()
        except Exception as exc:
            note(f"拉起飞书桥失败：{exc}")
        if rm.away_for(ev.key):
            if dfc.in_use() and dfc.find_root(ev.cwd):
                parts.append("feishu-away 的离开模式开着，但这是 devflow 项目：这里的确认由 devflow 处理（/devflow:away），本插件不发飞书。")
            else:
                who = rm.away_info().get("project")
                parts.append(f"离开模式开着{'（在「' + who + '」里开的，管整台电脑）' if who else ''}：用户不在电脑前，"
                             "授权、选择题、停下等回复会发到飞书，hook 停住等用户在手机上点，照常往下做即可；"
                             "要用户拿主意时把问题写在这一轮回复的最后再结束。用户在这个项目的会话里发消息时，这个项目改回电脑上问。")
    if parts:
        emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(parts)}})


HANDLERS = {"permission": permission, "question": question, "stop": stop, "stop-failure": stop_failure,
            "prompt": prompt, "session-start": session_start}


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        HANDLERS[mode](parse(mode, sys.stdin.buffer.read()))
    except Exception as exc:  # U5：出任何错都放行，Claude Code 照常在电脑上问
        note(f"hook（{mode}）出错，已放行：{type(exc).__name__}: {exc}")
    sys.stdout.flush()
    os._exit(0)  # 不等可能还在的子线程；退出码一定是 0


if __name__ == "__main__":
    main()
