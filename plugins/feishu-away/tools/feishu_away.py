"""飞书桥 + 命令行：常驻后台把要用户点的事发成飞书卡片、收点击写回本机；另带 setup / status / away / doctor 等命令。

需求：R-001（away on/off）、R-002～R-007（卡片、点击、聊天打字、表情）、R-008（setup、绑定、改绑）、R-012（单实例、换代、
--fake）、R-014（只认绑定的人、Secret 不进输出）、R-016（doctor）、R-017（脚本没了就退出）。设计见 design.md。

为什么要它（沿用 devflow D41）：hook 每次是新进程，没法常驻连飞书；飞书桥用飞书的“长连接”收点击（电脑主动连飞书，
不用公网 IP），长连接只能靠飞书官方的 lark-oapi 包。一台电脑一个飞书应用：长连接不广播，两台连同一个应用时点击随机送到一台。
卡片只认第一次点击、只认绑定的人；用户写给 Claude 的话先加“已读”，这一轮做完换“完成”。

用法（python 换成装了 lark-oapi 的那个）：
    python feishu_away.py setup [--print-command] [--rebind]   填应用 ID 和 Secret / 打印给用户自己跑的命令 / 改绑
    python feishu_away.py status | start | stop | test
    python feishu_away.py away on --project <路径> | away off
    python feishu_away.py doctor [--json]
    python feishu_away.py run [--fake]                          前台跑飞书桥（--fake 不连飞书，测试用）
在飞书上给机器人发“离开”“回来”“状态”也能开关离开模式、看状态。
"""
import argparse
import getpass
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import devflow_compat as dfc  # noqa: E402
import feishu_away_remote as rm  # noqa: E402

SCRIPT = Path(__file__).resolve()
MIN_CLAUDE = (2, 1, 78)  # StopFailure 事件的引入版本（二手资料，design.md「实验」；第 5 步实测时核对）

# 卡片样式沿用 devflow（用户 2026-12-08 在三版里挑的）：彩色标题栏 + 图标标题 + 一句提示，最上面灰底小方块写项目、电脑、时间。
COLORS = {"permission": "orange", "question": "violet", "reply": "blue", "notice": "indigo"}
ICONS = {"permission": "🔐", "question": "🤔", "reply": "💬", "notice": "🔔"}
TAGLINES = {"permission": "你点了允许，它才接着做", "question": "选好了，它就接着做", "reply": "回一句，它就接着做", "notice": ""}
TILE_BG = "grey-100"
TONES = {"allow": "green", "ok": "green", "answer": "green", "go": "green", "reply": "green",
         "end": "turquoise", "deny": "red", "local": "grey"}
RESULT_ICONS = {"deny": "⛔", "local": "💻", "end": "👋"}
KEEP_DAYS = 2      # 发送记录、答案留这么久，晚到的点击能提示“已经处理过”
ACK_KEEP_DAYS = 7  # “已读”等“完成”的记录留这么久：Claude 一轮可能做很久
EMOJI = {"read": "Get", "done": "DONE"}  # 飞书表情 emoji_type（区分大小写）；config.json 的 emoji_read / emoji_done 可换
HELP = ("我是 {m} 上的 feishu-away 🤖 可以这样用：\n"
        "👋 发“离开”：开离开模式，要你确认的事发到这里，Claude 停住等你点\n"
        "🔙 发“回来”：所有项目都关掉离开模式，回到电脑上处理（在电脑上哪个项目里给 Claude 发消息，那个项目就自动改回电脑上问）\n"
        "📊 发“状态”：看离开模式开没开、有几件事在等你\n"
        "💬 Claude 停下等你回复时，直接在这里打字也算回复")
AWAY_WORDS, BACK_WORDS, STATUS_WORDS = ("离开", "away"), ("回来", "back"), ("状态", "status")


def _stamp(t=None) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(t or time.time()))


def log(text: str) -> None:
    sys.stderr.buffer.write(f"[{_stamp()}] {text}\n".encode("utf-8"))
    sys.stderr.flush()


# ---------- 卡片（飞书卡片 JSON 2.0） ----------

def _pt(text, limit=100) -> dict:
    return {"tag": "plain_text", "content": str(text)[:limit]}


def _md(text: str) -> str:
    """飞书 Markdown 会把 < 开头的当标签（<at>、<font>）：代码块外的 < 转义成实体。"""
    parts = re.split(r"(```.*?```)", text or "", flags=re.S)
    return "".join(p if p.startswith("```") else p.replace("<", "&#60;") for p in parts)


def _tile(label: str, value: str) -> dict:
    # 值单独成一个元素、不加粗：项目名在卡片 JSON 里就是它本身，一眼对得上（T-R001-1 查项目栏）
    return {"tag": "column", "width": "weighted", "weight": 1, "background_style": TILE_BG, "padding": "8px 10px 8px 10px",
            "vertical_spacing": "2px", "elements": [{"tag": "markdown", "content": f"<font color='grey'>{label}</font>", "text_size": "notation"},
                                                    {"tag": "markdown", "content": _md(str(value))}]}


def _tiles(req: dict) -> dict:
    tiles = [_tile(label, v) for label, v in (("📁 项目", req.get("project")), ("💻 电脑", req.get("machine"))) if v]
    tiles.append(_tile("⏰ 时间", time.strftime("%H:%M", time.localtime(req.get("created") or time.time()))))
    return {"tag": "column_set", "horizontal_spacing": "8px", "columns": tiles}


def _option(label) -> dict:
    v = str(label)[:100]
    # 值和显示文字取同一个：文档没说清 initial_option 认值还是认文字，这样两种都对得上（沿用 devflow）
    return {"text": _pt(v), "value": v}


def _button(req: dict, b: dict, in_form: bool) -> dict:
    d = {"tag": "button", "type": b.get("style") or "default", "text": _pt(b["text"]),
         "behaviors": [{"type": "callback", "value": {"rid": req["id"], "act": b["act"]}}]}  # 回调值格式是单向门 U10
    if in_form:
        d["name"] = "b_" + re.sub(r"\W", "_", b["act"])
        d["form_action_type"] = "submit"
    return d


def _buttons_row(req: dict, buttons: list, in_form: bool) -> dict:
    return {"tag": "column_set", "flex_mode": "flow",
            "columns": [{"tag": "column", "width": "auto", "elements": [_button(req, b, in_form)]} for b in buttons]}


def _field(f: dict) -> list:
    out = [{"tag": "markdown", "content": _md(f["label"])}] if f.get("label") else []
    if f.get("type") == "select":
        d = {"tag": "multi_select_static" if f.get("multi") else "select_static", "name": f["name"],
             "required": f.get("required", True), "width": "fill",
             "placeholder": _pt(f.get("placeholder") or "请选择"), "options": [_option(o) for o in f.get("options") or []]}
        if f.get("default") and not f.get("multi"):
            d["initial_option"] = str(f["default"])[:100]
        out.append(d)
    else:
        d = {"tag": "input", "name": f["name"], "required": bool(f.get("required")), "width": "fill", "max_length": 1000,
             "placeholder": _pt(f.get("placeholder") or "可不填")}
        if f.get("multiline"):
            d.update(input_type="multiline_text", rows=3)
        out.append(d)
    return out


def build_card(req: dict, closed: str = "", tone: str = "") -> dict:
    """按一件事生成卡片；closed 不为空时生成“已处理 / 已失效”的样子：没有按钮，最后一行写结果，标题栏按结果配色。
    一句提示放正文第一行（不用标题栏的副标题字段）。"""
    icon = req.get("icon") or ICONS.get(req.get("kind"), "")
    title = f"{icon} {req.get('title') or 'feishu-away'}" if icon else str(req.get("title") or "feishu-away")
    header = {"title": _pt(title, 200),
              "template": TONES.get(tone, "grey") if closed else (req.get("color") or COLORS.get(req.get("kind"), "blue"))}
    els = [_tiles(req)]
    tagline = req.get("tagline") or TAGLINES.get(req.get("kind"), "")
    if tagline and not closed:
        els.append({"tag": "markdown", "content": f"<font color='grey'>{_md(tagline)}</font>", "text_size": "notation"})
    els.append({"tag": "markdown", "content": _md(req.get("body") or "（没有正文）")})
    if closed:
        els += [{"tag": "hr"}, {"tag": "markdown", "content": _md(closed)}]
    elif req.get("fields"):
        form = []
        for f in req["fields"]:
            form += _field(f)
        if req.get("buttons"):
            form.append(_buttons_row(req, req["buttons"], True))
        els.append({"tag": "form", "name": "f_" + req["id"].replace("-", "_"), "elements": form})
    elif req.get("buttons"):
        els.append(_buttons_row(req, req["buttons"], False))
    return {"schema": "2.0", "config": {"update_multi": True, "width_mode": "default", "summary": {"content": title[:60]}},
            "header": header, "body": {"elements": els}}


def _result_line(req: dict, b: dict, text: str, form: dict, at: float) -> str:
    line = f"{RESULT_ICONS.get(b.get('act'), '✅')} **{b.get('result') or b['text']}** · {_stamp(at)}"
    if form:
        names = {f["name"]: f.get("short") or f["name"] for f in req.get("fields") or [] if f.get("type") == "select"}
        picked = [f"{names[k]}：{'、'.join(map(str, v)) if isinstance(v, list) else v}" for k, v in form.items() if k in names and v]
        if picked:
            line += "\n" + "\n".join(picked)
    if text:
        line += f"\n你写的：{text}"
    return line


def react_path(message_id: str) -> Path:
    return rm.base() / "reacts" / (re.sub(r"[^\w.-]", "_", message_id or "x") + ".json")


# ---------- 飞书桥本体：和飞书 SDK 分开，测试时换成假的发送器 ----------

class Bridge:
    """sender 要有 send_card(open_id, card, uuid) -> message_id、patch_card、send_text、add_reaction -> reaction_id、
    delete_reaction；可选 user_name(open_id) -> 名字（查通讯录，没权限时返回空）。"""

    def __init__(self, sender, cfg: dict):
        self.sender, self.cfg = sender, dict(cfg)
        self.outbox = queue.Queue()
        self.seen = {}        # 飞书可能重推同一条消息：记下最近处理过的消息 ID
        self.fails = {}
        self.react_error = ""
        self.started = time.time()
        self.lock_cleared = False
        self.cfg_mtime = self._cfg_mtime()

    # ----- 心跳（R-012）：每轮写一次；第一次写时删掉拉起锁（设计：锁留到飞书桥起来） -----
    def heartbeat(self, connected: bool = True) -> None:
        rm.save(rm.base() / "bridge.json", {"pid": os.getpid(), "beat": time.time(), "started": self.started,
                                            "connected": bool(connected), "machine": rm.machine(),
                                            "version": rm.plugin_version(), "react_error": self.react_error})
        if not self.lock_cleared:
            rm.release_lock()
            self.lock_cleared = True

    # ----- config.json 改了就重读：setup --rebind、重填 Secret 立刻对在跑的飞书桥生效（设计评审严重 4） -----
    @staticmethod
    def _cfg_mtime() -> float:
        try:
            return (rm.base() / "config.json").stat().st_mtime
        except OSError:
            return 0.0

    def reload_config(self) -> None:
        m = self._cfg_mtime()
        if m == self.cfg_mtime:
            return
        self.cfg_mtime = m
        c = rm.config()
        if c:  # 文件坏了就留着内存里的旧配置，不让飞书桥失去绑定人
            self.cfg = dict(c)

    # ----- 记录 -----
    def _sent_path(self, rid: str) -> Path:
        return rm.base() / "sent" / f"{rid}.json"

    def _sent(self, rid: str):
        return rm.load(self._sent_path(rid))

    def _close(self, rid: str, sent: dict, closed: str, patch: bool, tone: str = "") -> None:
        if patch and sent.get("message_id"):
            self.outbox.put(("patch", sent["message_id"], build_card(sent["req"], closed, tone)))
        sent.update(state="closed", closed=closed, closed_at=time.time(), tone=tone)
        rm.save(self._sent_path(rid), sent)

    def _stat(self, what: str) -> None:
        p = rm.base() / "stats.json"
        s = rm.load(p) or {}
        s[what] = int(s.get(what) or 0) + 1
        rm.save(p, s)

    # ----- 用户点卡片（飞书要求 3 秒内回，这里只读写本机文件） -----
    def on_click(self, open_id: str, rid: str, act: str, form: dict) -> dict:
        if open_id != self.cfg.get("open_id"):  # R-014：只认绑定的人
            return {"toast": {"type": "error", "content": "只有绑定的人能点这张卡片"}}
        sent = self._sent(rid) or {}
        req = sent.get("req") or rm.load(rm.base() / "requests" / f"{rid}.json")
        if not req:
            return {"toast": {"type": "info", "content": "这件事已经结束了"}}
        if sent.get("state") == "closed":
            return {"toast": {"type": "info", "content": "已经处理过了"},
                    "card": {"type": "raw", "data": build_card(req, sent.get("closed") or "已处理", sent.get("tone") or "")}}
        b = next((x for x in req.get("buttons") or [] if x.get("act") == act), None)
        if not b:
            return {"toast": {"type": "error", "content": "这张卡片上没有这个按钮"}}
        form = {k: v for k, v in (form or {}).items() if not str(k).startswith("b_")}
        text = str(form.pop("text", "") or "").strip()
        if b.get("need_text") and not text:
            return {"toast": {"type": "warning", "content": f"先写一句再点「{b['text']}」"}}
        if not rm.record_answer(rid, act, text, form, open_id):
            why = rm.cancelled(rid)
            closed = f"已失效：{why}" if why else "已经处理过了"
            if sent:
                self._close(rid, sent, closed, patch=False)
            return {"toast": {"type": "info", "content": closed}, "card": {"type": "raw", "data": build_card(req, closed)}}
        if act == "local" and req.get("pkey"):
            rm.mark_here(req["pkey"], req.get("project") or "")  # 只把这个项目改回电脑上问（R-006）
        if not req.get("test"):
            self._stat("clicks")
        self._ack(req, act, sent.get("message_id"))
        closed = _result_line(req, b, text, form, time.time())
        if sent:
            self._close(rid, sent, closed, patch=False, tone=act)
        return {"toast": {"type": "success", "content": b.get("result") or "已收到"},
                "card": {"type": "raw", "data": build_card(req, closed, act)}}

    # ----- 用户给机器人发文字 -----
    def on_text(self, open_id: str, text: str, msg_id: str = "") -> None:
        if msg_id:
            if msg_id in self.seen:
                return
            self.seen[msg_id] = time.time()
        text = (text or "").strip()
        if not self.cfg.get("open_id"):
            self._bind(open_id, msg_id)
            return
        if open_id != self.cfg["open_id"]:
            # 绑定后不再改绑（R-008）：告诉对方这台电脑已绑定了别人，绑定人要改用 setup --rebind
            self.outbox.put(("text", open_id, "这台电脑的机器人已经绑定了别人，你发的消息不会转给 Claude。"))
            return
        word = text.strip("。.!！ ")
        # 先回表情再做别的：用户一眼看到电脑收到了。离开 / 回来 / 状态当场做完，直接标“完成”
        self._react(msg_id, "done" if word in AWAY_WORDS + BACK_WORDS + STATUS_WORDS else "read")
        if word in AWAY_WORDS:
            rm.set_away(True, "飞书")
            self.outbox.put(("text", open_id, f"👋 离开模式开了，放心去忙吧\n🔔 {rm.machine()} 上所有项目要你点的事都会发到这里\n"
                                              "💻 回到电脑在哪个项目里给 Claude 发消息，那个项目就改回电脑上问\n🔙 全部关掉：在这里回“回来”"
                                              + devflow_note()))
        elif word in BACK_WORDS:
            rm.set_away(False, "飞书")
            self.outbox.put(("text", open_id, "🔙 欢迎回来！离开模式关了，之后回到电脑上问。\n还在等的卡片会改成“已失效”。"))
        elif word in STATUS_WORDS:
            self.outbox.put(("text", open_id, self.status_text()))
        else:
            replies = [r for r in rm.open_requests() if r.get("kind") == "reply" and rm.waiter_fresh(r["id"])
                       and not rm.answer_of(r["id"]) and not rm.cancelled(r["id"])]
            if len(replies) == 1:  # R-004：恰好一张在等，聊天里打字等同「发送」
                r = replies[0]
                b = next((x for x in r["buttons"] if x["act"] == "reply"), {"act": "reply", "text": "发送", "result": "已发给 Claude"})
                if rm.record_answer(r["id"], "reply", text, {}, open_id):
                    sent = self._sent(r["id"])
                    if sent:
                        self._close(r["id"], sent, _result_line(r, b, text, {}, time.time()), patch=True, tone="reply")
                    if msg_id:
                        rm.add_ack(r.get("ack"), msg_id)
                    return
            elif len(replies) > 1:
                self.outbox.put(("text", open_id, "有几处在等你回复，请在对应的卡片里写。"))
                return
            self.outbox.put(("text", open_id, HELP.format(m=rm.machine())))

    def _bind(self, open_id: str, msg_id: str) -> None:
        """第一次：谁先给机器人发消息就绑定谁。可用范围只放了用户自己，别人看不到这个机器人（R-008）。
        名字靠通讯录接口，要额外权限（U9 不加）：取不到就显示 open_id，请用户自己核对。"""
        name = ""
        lookup = getattr(self.sender, "user_name", None)
        if lookup:
            try:
                name = lookup(open_id) or ""
            except Exception as e:  # 没权限是常态，不算错
                log(f"查绑定人名字失败：{e}")
        self.cfg.update(open_id=open_id, owner_name=name)
        c = rm.config() or dict(self.cfg)
        c.update(open_id=open_id, owner_name=name)
        rm.save_config(c)
        self.cfg_mtime = self._cfg_mtime()
        self._react(msg_id, "done")
        who = name or open_id
        self.outbox.put(("text", open_id, f"✅ 已绑定：{who}。{rm.machine()} 上 Claude 要你确认的事会发到这里。\n"
                                          "如果这不是你本人，在电脑上运行 /feishu-away:setup 重新绑定。\n\n" + HELP.format(m=rm.machine())))

    # ----- 表情回复（R-007） -----
    def _react(self, message_id: str, which: str) -> None:
        if message_id:
            self.outbox.put(("react", message_id, which))

    def _ack(self, req: dict, act: str, message_id) -> None:
        """点的是“交给 Claude 去做”的按钮：卡片上加“已读”，等 hook 说做完再换“完成”。测试卡片当场换。"""
        if not message_id or act not in (req.get("ack_acts") or []):
            return
        self._react(message_id, "read")
        if req.get("ack_now"):
            self._react(message_id, "done")
        else:
            rm.add_ack(req.get("ack"), message_id)

    def _emoji(self, which: str) -> str:
        return self.cfg.get(f"emoji_{which}") or EMOJI[which]

    def _do_react(self, message_id: str, which: str) -> None:
        """真正加表情：“完成”要先删掉自己加的“已读”（飞书只许删自己加的）。记录存在 reacts/，飞书桥重启也接得上。"""
        path = react_path(message_id)
        st = rm.load(path) or {}
        if st.get("done") or (which == "read" and st.get("read")):
            return
        try:
            if which == "done" and st.get("read"):
                try:
                    self.sender.delete_reaction(message_id, st["read"])
                except Exception as e:  # 删不掉就两个表情都留着，不影响“完成”
                    log(f"删“已读”表情失败：{e}")
                st["read"] = ""
            st[which] = self.sender.add_reaction(message_id, self._emoji(which)) or "?"
            st.pop("error", None)
            self.react_error = ""
        except Exception as e:
            st["error"] = self.react_error = str(e)
            log(f"加表情失败（{which}）：{e}")
        st["at"] = time.time()
        rm.save(path, st)

    def take_done(self) -> None:
        d = rm.base() / "done"
        if not d.is_dir():
            return
        for p in sorted(d.glob("*.json")):
            for mid in (rm.load(p) or {}).get("messages") or []:
                self._react(mid, "done")
            rm.remove(p)

    def status_text(self) -> str:
        waiting = [r for r in rm.open_requests() if not r.get("notice") and rm.waiter_fresh(r["id"]) and not rm.answer_of(r["id"])]
        info = rm.away_info()
        who = f"（{time.strftime('%H:%M', time.localtime(info.get('at') or 0))} 在「{info['project']}」里开的）" \
            if info.get("on") and info.get("project") else ""
        here = rm.here_names()
        lines = [f"📊 {rm.machine()}", f"{'🟢 离开模式开着' + who if info.get('on') else '⚪ 离开模式关着'}"]
        if here:
            lines.append(f"💻 已回到电脑的项目（改在电脑上问）：{'、'.join(here)}")
        lines.append(f"⏳ 在等你的事 {len(waiting)} 件" + ("" if waiting else "，没有要点的"))
        lines += [f"  · {r.get('title')}" + (f"（📁 {r['project']}）" if r.get("project") else "") for r in waiting[:10]]
        return "\n".join(lines)

    # ----- 每秒一轮：发新卡片、把没人等的卡片改成失效、换表情、清理旧记录 -----
    def step(self) -> None:
        self.reload_config()
        for req in rm.open_requests():
            rid = req["id"]
            sent = self._sent(rid)
            if sent is None:
                if not req.get("notice") and not rm.waiter_fresh(rid):
                    rm.finish(rid)  # 还没发出去等的一方就走了：不用发
                    rm.remove(rm.base() / "requests" / f"{rid}.cancel")
                    continue
                self._send(req)
                continue
            if sent.get("state") == "closed":
                if req.get("notice") or rm.answer_of(rid) or rm.cancelled(rid) or not rm.waiter_fresh(rid):
                    rm.finish(rid)
                    rm.remove(rm.base() / "requests" / f"{rid}.cancel")
                continue
            if rm.answer_of(rid):
                continue  # 点击那一刻已经换好卡片；等的一方读到答案会删请求
            why = rm.cancelled(rid) or (None if rm.waiter_fresh(rid) else "电脑那边不再等了")
            if why:
                self._close(rid, sent, f"⌛ 已失效：{why}", patch=True)
                rm.finish(rid)
                rm.remove(rm.base() / "requests" / f"{rid}.cancel")
        self.take_done()
        self.flush()
        self.gc()

    def _send(self, req: dict) -> None:
        rid = req["id"]
        oid = self.cfg.get("open_id")
        try:
            if not oid:
                raise RuntimeError("还没绑定：先在飞书上给机器人发一条消息")
            mid = self.sender.send_card(oid, build_card(req), rid)
        except Exception as e:  # 发不出去：试三次，还不行就告诉等的一方，退回电脑上问（R-014）
            self.fails[rid] = self.fails.get(rid, 0) + 1
            log(f"发送失败（第 {self.fails[rid]} 次）{rid}：{e}")
            if self.fails[rid] >= 3:
                rm.record_answer(rid, "error", str(e))
                rm.save(self._sent_path(rid), {"req": req, "state": "closed", "closed": f"发送失败：{e}", "at": time.time()})
            return
        if not req.get("test"):
            self._stat("cards")
        rm.save(self._sent_path(rid), {"req": req, "message_id": mid, "state": "closed" if req.get("notice") else "open",
                                       "at": time.time()})

    def flush(self) -> None:
        while True:
            try:
                kind, target, payload = self.outbox.get_nowait()
            except queue.Empty:
                return
            try:
                if kind == "patch":
                    self.sender.patch_card(target, payload)
                elif kind == "react":
                    self._do_react(target, payload)
                else:
                    self.sender.send_text(target, payload)
            except Exception as e:
                log(f"{kind} 失败：{e}")

    def gc(self) -> None:
        now = time.time()
        for sub, days in (("sent", KEEP_DAYS), ("answers", KEEP_DAYS), ("acks", ACK_KEEP_DAYS), ("reacts", ACK_KEEP_DAYS),
                          ("done", ACK_KEEP_DAYS), ("here", KEEP_DAYS)):
            d = rm.base() / sub
            if d.is_dir():
                for p in d.glob("*.json"):
                    try:
                        if p.stat().st_mtime < now - days * 86400:
                            p.unlink()
                    except OSError:
                        pass
        for p in list(rm.base().glob("continued-*")) + list(rm.base().glob("*.tmp")):
            try:
                if p.stat().st_mtime < now - KEEP_DAYS * 86400:
                    p.unlink()
            except OSError:
                pass
        for k in [k for k, t in self.seen.items() if t < now - 600]:
            self.seen.pop(k, None)


def devflow_note() -> str:
    """devflow 在用时，提醒 devflow 项目不走本插件（U6，用户确认的取舍）。"""
    return "\n⚠️ 这台电脑装了 devflow：devflow 项目里的确认由 devflow 发（用 /devflow:away），本插件不发。" if dfc.in_use() else ""


# ---------- 接上飞书 SDK ----------

class LarkSender:
    def __init__(self, cfg: dict):
        import lark_oapi as lark
        self.lark = lark
        domain = lark.LARK_DOMAIN if cfg.get("domain") == "lark" else lark.FEISHU_DOMAIN
        self.client = (lark.Client.builder().app_id(cfg["app_id"]).app_secret(cfg["app_secret"])
                       .domain(domain).log_level(lark.LogLevel.ERROR).build())

    def _create(self, open_id: str, msg_type: str, content: str, uuid: str = ""):
        from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody
        body = CreateMessageRequestBody.builder().receive_id(open_id).msg_type(msg_type).content(content)
        if uuid:
            body = body.uuid(uuid)  # 同一件事 1 小时内只发一次：重试不会发出两张卡片
        resp = self.client.im.v1.message.create(
            CreateMessageRequest.builder().receive_id_type("open_id").request_body(body.build()).build())
        if not resp.success():
            raise RuntimeError(f"飞书返回 {resp.code}：{resp.msg}")
        return resp.data.message_id

    def send_card(self, open_id: str, card: dict, uuid: str) -> str:
        return self._create(open_id, "interactive", json.dumps(card, ensure_ascii=False), uuid)

    def send_text(self, open_id: str, text: str) -> None:
        self._create(open_id, "text", json.dumps({"text": text}, ensure_ascii=False))

    def patch_card(self, message_id: str, card: dict) -> None:
        from lark_oapi.api.im.v1 import PatchMessageRequest, PatchMessageRequestBody
        resp = self.client.im.v1.message.patch(PatchMessageRequest.builder().message_id(message_id).request_body(
            PatchMessageRequestBody.builder().content(json.dumps(card, ensure_ascii=False)).build()).build())
        if not resp.success():
            raise RuntimeError(f"飞书返回 {resp.code}：{resp.msg}")

    def add_reaction(self, message_id: str, emoji: str) -> str:
        # 要应用开通 im:message.reactions:write_only 权限（U9）
        from lark_oapi.api.im.v1 import CreateMessageReactionRequest, CreateMessageReactionRequestBody, Emoji
        resp = self.client.im.v1.message_reaction.create(
            CreateMessageReactionRequest.builder().message_id(message_id).request_body(
                CreateMessageReactionRequestBody.builder().reaction_type(Emoji.builder().emoji_type(emoji).build()).build()).build())
        if not resp.success():
            raise RuntimeError(f"飞书返回 {resp.code}：{resp.msg}")
        return resp.data.reaction_id

    def delete_reaction(self, message_id: str, reaction_id: str) -> None:
        from lark_oapi.api.im.v1 import DeleteMessageReactionRequest
        resp = self.client.im.v1.message_reaction.delete(
            DeleteMessageReactionRequest.builder().message_id(message_id).reaction_id(reaction_id).build())
        if not resp.success():
            raise RuntimeError(f"飞书返回 {resp.code}：{resp.msg}")

    def user_name(self, open_id: str) -> str:
        """查绑定人的名字：要通讯录权限，U9 没申请，多数公司会失败，失败时返回空（显示 open_id）。"""
        from lark_oapi.api.contact.v3 import GetUserRequest
        resp = self.client.contact.v3.user.get(GetUserRequest.builder().user_id(open_id).user_id_type("open_id").build())
        return resp.data.user.name if resp.success() and resp.data and resp.data.user else ""


class NullSender:
    """run --fake 用：不连飞书，发什么都只记日志（测试换代、卸载时用，R-012、R-017）。"""

    def __init__(self):
        self.n = 0

    def send_card(self, open_id, card, uuid):
        self.n += 1
        return f"om_fake{self.n}"

    def patch_card(self, message_id, card):
        pass

    def send_text(self, open_id, text):
        pass

    def add_reaction(self, message_id, emoji):
        return "r_fake"

    def delete_reaction(self, message_id, reaction_id):
        pass


def run(fake: bool = False) -> int:
    cfg = rm.config()
    if not cfg:
        log("还没配置：先运行 /feishu-away:setup")
        return 1
    b = rm.bridge_info()
    if rm.bridge_alive(b) and int(b.get("pid") or 0) != os.getpid() and rm.ver(b.get("version")) >= rm.ver(rm.plugin_version()):
        log("飞书桥已经在跑了（版本不比这份旧）")
        return 0
    if fake:
        sender, connected = NullSender(), (lambda: True)
    else:
        try:
            import lark_oapi as lark
            from lark_oapi.event.callback.model.p2_card_action_trigger import P2CardActionTriggerResponse
        except ImportError:
            rm.save(rm.base() / "bridge.json", {"pid": os.getpid(), "beat": 0, "error": "没装 lark-oapi"})
            log(f'没装 lark-oapi：运行 "{sys.executable}" -m pip install lark-oapi')
            return 1
        sender = LarkSender(cfg)
    bridge = Bridge(sender, cfg)
    creds = (cfg.get("app_id"), cfg.get("app_secret"), cfg.get("domain"))
    rm.remove(rm.base() / "stop")

    def tick() -> None:
        """每轮：脚本没了（卸载、旧缓存被清，R-017）、收到写给自己的 stop、应用凭证换了（要重连）就退出。"""
        if not SCRIPT.exists():
            log("插件脚本不在了（卸载或升级后清理），退出")
            rm.remove(rm.base() / "bridge.json")
            os._exit(0)
        if rm.stop_meant_for_me():
            rm.remove(rm.base() / "stop")
            rm.remove(rm.base() / "bridge.json")
            log("收到停止指令，退出")
            os._exit(0)
        c = rm.config() or {}
        if c and (c.get("app_id"), c.get("app_secret"), c.get("domain")) != creds:
            log("应用 ID 或 Secret 换了，退出让下一个会话用新配置拉起")
            rm.remove(rm.base() / "bridge.json")
            os._exit(0)
        bridge.heartbeat(connected=connected())
        bridge.step()

    def loop():
        while True:
            try:
                tick()
            except Exception as e:
                log(f"轮询出错：{e}")
            time.sleep(1)

    if fake:
        log("飞书桥（假）启动")
        loop()
        return 0

    def on_card(data):
        try:
            ev = data.event
            value = (ev.action.value or {}) if ev.action else {}
            res = bridge.on_click(ev.operator.open_id if ev.operator else "", str(value.get("rid") or ""),
                                  str(value.get("act") or ""), (ev.action.form_value or {}) if ev.action else {})
        except Exception as e:
            log(f"处理点击出错：{e}")
            res = {"toast": {"type": "error", "content": "电脑上处理出错了，看 bridge.log"}}
        return P2CardActionTriggerResponse(res)

    def on_message(data):
        try:
            ev = data.event
            msg = ev.message
            if msg.chat_type != "p2p":
                return
            text = json.loads(msg.content or "{}").get("text", "") if msg.message_type == "text" else ""
            bridge.on_text(ev.sender.sender_id.open_id, text, msg.message_id)
        except Exception as e:
            log(f"处理消息出错：{e}")

    handler = (lark.EventDispatcherHandler.builder("", "")
               .register_p2_card_action_trigger(on_card)
               .register_p2_im_message_receive_v1(on_message).build())
    domain = lark.LARK_DOMAIN if cfg.get("domain") == "lark" else lark.FEISHU_DOMAIN
    ws = lark.ws.Client(cfg["app_id"], cfg["app_secret"], event_handler=handler, domain=domain, log_level=lark.LogLevel.WARNING)
    # 私有属性：SDK 没提供“连上没有”的接口；取不到时按连上算，发送失败会在 _send 里退回（风险表：lark 升级改名）
    connected = lambda: getattr(ws, "_conn", True) is not None  # noqa: E731
    threading.Thread(target=loop, daemon=True).start()
    log(f"飞书桥启动（{rm.machine()}，{rm.plugin_version()}）")
    ws.start()  # 一直跑，断线自动重连
    return 0


# ---------- 命令行 ----------

def _q(path: str) -> str:
    """命令里的路径：不带空格时不加引号，PowerShell 和 zsh 都能直接粘贴运行；带空格才加（PowerShell 里要在前面加 &）。"""
    return f'"{path}"' if " " in path else path


def print_command() -> int:
    """R-008：Claude 只打印这条命令，用户在自己的终端里运行、输入 Secret，Secret 不进对话。"""
    line = f"{_q(sys.executable)} {_q(str(SCRIPT))} setup"
    print("在你自己的终端（PowerShell 或 终端.app）里运行下面这一行，按提示填 App ID 和 App Secret（Secret 输入时不显示）：")
    print(line)
    if line.startswith('"'):  # 解释器路径带空格加了引号：PowerShell 会把开头的引号串当成字符串，要用 & 调用
        print("（PowerShell 里在这一行前面加一个 & 和空格再运行）")
    if not _has_lark(sys.executable):
        print(f'先装飞书的包：{_q(sys.executable)} -m pip install lark-oapi')
    return 0


def _has_lark(py: str) -> bool:
    if py == sys.executable:
        import importlib.util
        return importlib.util.find_spec("lark_oapi") is not None
    try:
        return subprocess.run([py, "-c", "import lark_oapi"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _ask(prompt: str) -> str:
    print(prompt, end="", flush=True)
    return sys.stdin.readline().strip()


def cmd_setup(print_cmd: bool = False, rebind: bool = False) -> int:
    if print_cmd:
        return print_command()
    c = rm.config() or {}
    if rebind:
        if not c:
            print("还没配置：先运行 /feishu-away:setup。")
            return 1
        c.update(open_id="", owner_name="")
        rm.save_config(c)
        print("已清掉绑定的人（还没绑定）。在飞书上给机器人发一条消息重新绑定（在跑的飞书桥马上生效）。")
        return 0
    print("在飞书开放平台建好企业自建应用后，在「凭证与基础信息」里能看到 App ID 和 App Secret。")
    app_id = _ask(f"App ID [{c.get('app_id', '')}]：") or c.get("app_id", "")
    if os.environ.get("FEISHU_AWAY_SECRET_STDIN") or not sys.stdin.isatty():
        secret = _ask("App Secret（直接回车保留原来的）：")  # 测试、管道里没有终端可隐藏输入；不回显输入的内容
    else:
        secret = getpass.getpass("App Secret（输入时不显示，直接回车保留原来的）：").strip()
    secret = secret or c.get("app_secret", "")
    name = _ask(f"这台电脑在飞书卡片上叫什么 [{c.get('machine') or rm.machine()}]：") or c.get("machine") or rm.machine()
    domain = _ask(f"用飞书还是 Lark 国际版（feishu / lark）[{c.get('domain', 'feishu')}]：") or c.get("domain", "feishu")
    zh = _ask(f"选择题和停下时的话是否一律要求中文（y / n）[{'y' if c.get('chinese_only') else 'n'}]：").lower()
    if not app_id or not secret:
        print("App ID 和 App Secret 都要填。")
        return 1
    same_app = c.get("app_id") == app_id
    new = {**c, "app_id": app_id, "app_secret": secret, "machine": name, "domain": "lark" if domain == "lark" else "feishu",
           "chinese_only": (zh == "y") if zh in ("y", "n") else bool(c.get("chinese_only")),
           "bridge_python": sys.executable,
           # open_id 每个应用不一样：换了应用就要重新绑定
           "open_id": c.get("open_id", "") if same_app else "", "owner_name": c.get("owner_name", "") if same_app else ""}
    rm.save_config(new)
    print(f"已保存到 {rm.base() / 'config.json'}（只有你能读，不在任何仓库里）。")
    if not _has_lark(sys.executable):
        print(f"还没装飞书的包：{_q(sys.executable)} -m pip install lark-oapi")
    # 在跑的飞书桥用的是旧凭证：让它退出，再按新配置拉起（设计评审严重 4 场景 B）
    b = rm.bridge_info()
    if rm.bridge_alive(b) and b.get("pid"):
        rm.save(rm.base() / "stop", {"pid": b.get("pid")})
        for _ in range(20):
            if not rm.bridge_alive():
                break
            time.sleep(0.5)
        rm.release_lock()
    rm.start_bridge()
    print("接着回到 Claude Code，跟着 /feishu-away:setup 的下一步做（改长连接、发版、绑定、测试卡片）。")
    return 0


def owner_text(c: dict) -> str:
    return f"{c['owner_name']}（{c['open_id']}）" if c.get("owner_name") else c.get("open_id", "")


def cmd_status() -> int:
    c = rm.config()
    b = rm.bridge_info()
    print(f"配置：{'有' if c else '没有（先运行 /feishu-away:setup）'}"
          + (f"，应用 {c['app_id']}，这台电脑叫「{c.get('machine') or rm.machine()}」" if c else ""))
    print(f"绑定的人：{'已绑定：' + owner_text(c) if c and c.get('open_id') else '还没绑定（在飞书上给机器人发一条消息）'}")
    if c and c.get("open_id") and not c.get("owner_name"):
        print("  （查不到名字：在飞书上确认是你本人给机器人发的第一条消息；不是的话运行 setup --rebind）")
    print(f"飞书桥：{'在跑，已连上' if rm.bridge_ready() else ('在跑，还没连上' if rm.bridge_alive() else '没在跑')}"
          + (f"（{b['error']}）" if b.get("error") else "") + (f"，版本 {b['version']}" if b.get("version") else ""))
    if b.get("react_error") and rm.bridge_alive():
        print(f"表情回复：失败（{b['react_error']}）。在开放平台开通 im:message.reactions:write_only 权限并发布新版本")
    print(f"离开模式：{'开着' if rm.away_on() else '关着'}")
    if rm.here_names():
        print(f"已回到电脑的项目（这些项目改在电脑上问）：{'、'.join(rm.here_names())}")
    waiting = [r for r in rm.open_requests() if not r.get("notice") and rm.waiter_fresh(r["id"])]
    print(f"在等你点的事：{len(waiting)} 件")
    for r in waiting:
        print(f"  · {r.get('title')}（{r.get('project') or ''}）")
    s = rm.load(rm.base() / "stats.json") or {}
    print(f"卡片统计：发了 {s.get('cards', 0)} 张，点了 {s.get('clicks', 0)} 次")
    return 0


def cmd_start() -> int:
    if not rm.config():
        print("还没配置：先运行 /feishu-away:setup")
        return 1
    ok = rm.ensure_bridge(15)
    print("飞书桥已连上。" if ok else f"飞书桥没连上，看日志 {rm.base() / 'bridge.log'}")
    return 0 if ok else 1


def cmd_stop() -> int:
    b = rm.bridge_info()
    if not rm.bridge_alive(b):
        print("飞书桥没在跑。")
        return 0
    rm.save(rm.base() / "stop", {"pid": b.get("pid")})
    for _ in range(20):
        if not rm.bridge_alive():
            print("飞书桥已停止。")
            return 0
        time.sleep(0.5)
    print("飞书桥没响应停止指令。")
    return 1


def cmd_away(on: bool, project: str = "") -> int:
    if not on:
        rm.set_away(False, "命令行")
        print("离开模式已关：要你确认的事回到电脑上问。")
        return 0
    if not rm.bound():  # R-001：没配好或没绑定时不打开，免得以后补了绑定悄悄生效
        print("离开模式没打开：飞书还没配好或没绑定。先运行 /feishu-away:setup，再在飞书上给机器人发一条消息。")
        return 1
    root = rm.project_root(project) if project else None
    name = root.name if root else ""
    rm.set_away(True, "命令行", name)
    in_devflow = bool(project) and dfc.in_use() and bool(dfc.find_root(project))
    if not rm.ensure_bridge(15):
        print(f"离开模式已开，但飞书桥没连上（看 {rm.base() / 'bridge.log'}）。连上之前照旧在电脑上问。")
        return 1
    # 总发一条通知：开了之后 Claude 接着干活，可能很久才停，用户在手机上要马上知道开好了、是哪个项目开的
    rm.new_request("notice", "离开模式已开启",
                   "⏸️ 碰到要你点的事，Claude 会停下来等你；别的活照常干\n"
                   "🔔 这台电脑上所有项目的确认都会发到这里，卡片上标着是哪个项目\n"
                   "💻 回到电脑在哪个项目里给 Claude 发消息，那个项目就改回电脑上问\n"
                   "🔙 全部关掉：在这里回“回来”" + devflow_note(),
                   project=name, notice=True, extra={"icon": "👋", "tagline": "放心去忙吧 ☕ 要你点的事会发到这里"})
    print(f"离开模式已开（在「{name or '命令行'}」里开的，管整台电脑，飞书上已发通知）：要你确认的事会发到飞书，Claude 停住等你点。"
          "在哪个项目里给 Claude 发消息，那个项目就改回电脑上问；全部关掉运行 /feishu-away:away 关 或在飞书上发“回来”。")
    if in_devflow:
        print("注意：这是 devflow 项目，本插件在这里不发飞书；这个项目要飞书确认请用 /devflow:away。")
    return 0


def cmd_test() -> int:
    if not rm.bound():
        print("还没配好或没绑定：先运行 /feishu-away:setup，再在飞书上给机器人发一条消息。")
        return 1
    if not rm.ensure_bridge(15):
        print(f"飞书桥没连上，看 {rm.base() / 'bridge.log'}")
        return 1
    rid = rm.new_request("notice", "测试：点一下", "👉 点「收到」，电脑上的测试命令就会结束\n✅ 点完卡片下面会出“完成”表情",
                         buttons=[{"act": "ok", "text": "收到", "style": "primary", "result": "测试通过"}], notice=False,
                         extra={"ack_acts": ["ok"], "ack_now": True, "icon": "🧪", "tagline": "看看飞书来回通不通 👀", "test": True})
    print("测试卡片已发出，等你在飞书上点「收到」（最多 5 分钟）……")
    end, last, a = time.time() + 300, 0.0, None
    while time.time() < end:
        a = rm.answer_of(rid)
        if a:
            rm.finish(rid)
            break
        if time.time() - last >= rm.BEAT_EVERY:
            rm._beat(rid)
            last = time.time()
        time.sleep(1)
    if not a:
        rm.cancel(rid, "测试超时")
        print("5 分钟没收到点击：看 status 和 bridge.log。")
        return 1
    print("收到点击，飞书来回都通了。")
    mid = (rm.load(rm.base() / "sent" / f"{rid}.json") or {}).get("message_id") or ""
    for _ in range(15):
        st = rm.load(react_path(mid)) or {}
        if st.get("done"):
            print("表情回复也通了：卡片下面是“完成”表情。")
            return 0
        if st.get("error"):
            print(f"表情回复失败：{st['error']}\n在开放平台「权限管理」开通 im:message.reactions:write_only，再创建版本并发布，然后重跑 test。")
            return 1
        time.sleep(1)
    print("没等到表情回复的结果：看 bridge.log。")
    return 1


# ---------- doctor（R-016） ----------

def _git_bash() -> str:
    """Claude Code 在 Windows 上靠 Git Bash 跑 hook（U4）。按它找 Git Bash 的顺序看：环境变量、git 旁边、默认安装位置。"""
    cands = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH") or ""]
    git = shutil.which("git")
    if git:
        g = Path(git).resolve()
        cands += [str(g.parent.parent / "bin" / "bash.exe"), str(g.parent.parent.parent / "bin" / "bash.exe")]
    cands += [r"C:\Program Files\Git\bin\bash.exe", r"C:\Program Files (x86)\Git\bin\bash.exe"]
    return next((c for c in cands if c and Path(c).is_file()), "")


def _claude_version() -> tuple:
    exe = shutil.which("claude")
    if not exe:
        return ()
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, timeout=30).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ()
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return tuple(int(x) for x in m.groups()) if m else ()


def doctor_items(cwd: str = "") -> list:
    """逐项检查；level 为 fail 的没过就整体不通过，warn 只提醒。FEISHU_AWAY_DOCTOR_ASSUME 列出的 id 当已通过（测试用，跟机器有关的项）。"""
    assume = {x.strip() for x in (os.environ.get("FEISHU_AWAY_DOCTOR_ASSUME") or "").split(",") if x.strip()}
    items = []

    def add(id_, level, ok, msg, fix=""):
        ok = True if id_ in assume else bool(ok)
        items.append({"id": id_, "ok": ok, "level": level, "msg": msg, "fix": "" if ok else fix})

    interp = rm.load(rm.base() / "interp.json") or {}
    hook_py = interp.get("python") or ""
    add("python", "fail", hook_py and rm.ver(interp.get("version")) >= (3, 8),
        f"hook 用的解释器：{hook_py or '还没记录'} {interp.get('version') or ''}",
        "装 Python 3.8 以上，然后开一个新的 Claude Code 会话让 hook 记录（没有记录说明 hook 还没跑过或起不来）")
    if os.name == "nt":
        bash = _git_bash()
        add("gitbash", "fail", bash, f"Git Bash：{bash or '没找到'}",
            "装 Git for Windows（https://git-scm.com/download/win），Claude Code 靠它跑插件的 hook；装好后重开 Claude Code")
    c = rm.config()
    bpy = rm.bridge_python()
    lark_ok = bool(interp.get("lark")) and _has_lark(bpy)
    add("lark", "fail", lark_ok, f"飞书的包 lark-oapi：hook 的解释器{'有' if interp.get('lark') else '没有'}，飞书桥的解释器 {bpy}",
        f'{_q(hook_py or bpy)} -m pip install lark-oapi' + (f"；{_q(bpy)} -m pip install lark-oapi" if hook_py and hook_py != bpy else ""))
    cv = _claude_version()
    add("claude", "fail", cv and cv >= MIN_CLAUDE, f"Claude Code：{'.'.join(map(str, cv)) or '没找到 claude 命令'}",
        f"运行 claude update（要 {'.'.join(map(str, MIN_CLAUDE))} 以上）")
    try:
        import usage_limit
        off = usage_limit.auto_continue_off(cwd or None)
    except Exception:
        off = ""
    add("autocontinue", "warn", not off, "额度重置后自动接着做：" + ("被关了（" + off + "）" if off else "开着"),
        f"在 {off} 里删掉 \"autoContinueAtUsageLimit\": false")
    add("config", "fail", c, f"配置：{'有，应用 ' + c['app_id'] if c else '没有'}", "运行 /feishu-away:setup")
    if c and os.name != "nt":
        p = rm.base() / "config.json"
        if p.stat().st_mode & 0o077:
            try:
                os.chmod(p, 0o600)  # 直接修好：只有自己能读
            except OSError:
                pass
        add("config_perm", "warn", not (p.stat().st_mode & 0o077), "config.json 只有自己能读", f"chmod 600 {p}")
    add("bound", "fail", c and c.get("open_id"), f"绑定的人：{owner_text(c) if c and c.get('open_id') else '还没绑定'}",
        "在飞书上给这台电脑的机器人发一条消息")
    b = rm.bridge_info()
    add("bridge", "fail", rm.bridge_ready(), f"飞书桥：{'在跑，已连上' if rm.bridge_ready() else '没连上'}" + (f"（{b['error']}）" if b.get("error") else ""),
        f"运行 python {_q(str(SCRIPT))} start；还不行看 {rm.base() / 'bridge.log'}（常见：Secret 填错、事件没改成长连接、应用没发版）")
    reacts = rm.base() / "reacts"
    tried = reacts.is_dir() and any(reacts.glob("*.json"))
    add("react", "warn", tried and not b.get("react_error"),
        "表情回复：" + (f"失败（{b['react_error']}）" if b.get("react_error") else ("通了" if tried else "还没试过")),
        "开通 im:message.reactions:write_only 并发版，然后运行 test" if b.get("react_error") else "运行 test 发一张测试卡片试一次")
    same = bool(c) and dfc.in_use() and dfc.app_id() == c.get("app_id")
    add("devflow_app", "fail", not same, "和 devflow 用的飞书应用：" + ("同一个（会抢点击）" if same else "不冲突"),
        "给本插件另建一个飞书应用（长连接不广播，同一个应用两边会随机收到点击），然后重新 /feishu-away:setup")
    return items


def cmd_doctor(as_json: bool = False) -> int:
    items = doctor_items(os.getcwd())
    ok = all(i["ok"] for i in items if i["level"] == "fail")
    if ok:
        rm.save(rm.base() / "doctor.json", {"version": rm.plugin_version(), "at": time.time()})
    if as_json:
        print(json.dumps({"ok": ok, "items": items}, ensure_ascii=False))
    else:
        for i in items:
            mark = "✅" if i["ok"] else ("❌" if i["level"] == "fail" else "⚠️")
            print(f"{mark} {i['msg']}" + (f"\n   修复：{i['fix']}" if i["fix"] else ""))
        print("全部通过。" if ok else "有没过的项，照上面的修复办法处理后再运行一次。")
    return 0 if ok else 1


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):  # 中文 Windows 控制台默认 GBK，打印表情会崩（devflow 踩过）
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="feishu-away 飞书桥")
    ap.add_argument("action", choices=["setup", "status", "start", "stop", "away", "test", "run", "doctor"])
    ap.add_argument("value", nargs="?", choices=["on", "off"])
    ap.add_argument("--project", default="", help="away on 时在哪个项目里开的：飞书通知和“状态”里写明")
    ap.add_argument("--print-command", action="store_true", help="setup：只打印给用户在自己终端里跑的命令")
    ap.add_argument("--rebind", action="store_true", help="setup：清掉绑定的人，重新绑定")
    ap.add_argument("--fake", action="store_true", help="run：不连飞书（测试用）")
    ap.add_argument("--json", action="store_true", help="doctor：输出 JSON")
    a = ap.parse_args()
    if a.action == "away":
        return cmd_away(a.value != "off", a.project)
    if a.action == "setup":
        return cmd_setup(a.print_command, a.rebind)
    if a.action == "run":
        return run(a.fake)
    if a.action == "doctor":
        return cmd_doctor(a.json)
    return {"status": cmd_status, "start": cmd_start, "stop": cmd_stop, "test": cmd_test}[a.action]()


if __name__ == "__main__":
    sys.exit(main())
