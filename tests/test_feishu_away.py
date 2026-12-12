"""feishu-away 验收测试（spec.md「测试计划」T-R001～T-R017）。

为什么这样测：真连飞书要建应用、要手机点，没法每次改完都试。这里只从三个对外的口子驱动插件：
- hook：像 Claude Code 一样把事件 JSON 喂进 hooks/feishu_away_hooks.py 的 stdin，看 stdout 的决定和用时；
- 飞书：用假的发送器（FakeSender）收卡片（飞书收到什么就是行为），用 Bridge.on_click / on_text 模拟手机上的点击和打字；
- 命令行：tools/feishu_away.py 的 away / status / doctor / setup / run。
本机文件协议（~/.feishu-away/ 下的 requests、answers……）是实现细节，测试不读不写它，只写用户可见的 config.json（setup 产出的格式）。
devflow 共存（R-009）用临时目录里造的假 devflow 文件。全部在临时 HOME 里跑，不碰真实的 ~/.feishu-away、~/.devflow。

“靠等超时也能拿到空输出”是这类测试最大的坑（无上下文评审 2026-12-12 指出）：凡是断言“不输出 / 放行”的，同时断言用时远小于等待上限、
并且没有多发卡片。驱动层的名字（文件、事件模式、按钮、字段、命令参数）都集中在下面的常量里，第 3 步改名只改这里。
用法：python tests/test_feishu_away.py
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, threading, time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):  # 中文 Windows 控制台默认 GBK，打印 ✅ 会崩（devflow 踩过）
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

# ---------- 驱动层常量（design.md 3d） ----------
REPO = Path(__file__).resolve().parent.parent
PLUG = REPO / "plugins" / "feishu-away"
HOOK_REL = Path("hooks") / "feishu_away_hooks.py"
CLI_REL = Path("tools") / "feishu_away.py"
HOOK, CLI = PLUG / HOOK_REL, PLUG / CLI_REL
TOOLS = PLUG / "tools"
M_START, M_PERM, M_QUESTION, M_STOP, M_FAIL, M_PROMPT = "session-start", "permission", "question", "stop", "stop-failure", "prompt"
A_ALLOW, A_DENY, A_LOCAL, A_REPLY, A_GO, A_END, A_ANSWER = "allow", "deny", "local", "reply", "go", "end", "answer"
F_TEXT = "text"
F_Q = "q{}"                      # 选择题第 i 题的表单字段名
CMD_MARK = "<!-- feishu-away-cmd -->"   # /feishu-away:away 命令文件里埋的标记
DOCTOR = ["doctor", "--json"]    # 输出 {"ok": bool, "items": [{"id", "ok", "fix"}]}
DOCTOR_ASSUME = "python,lark,claude,autocontinue"  # 跟机器有关的检查项，测试里当它们已通过
EMOJI_READ, EMOJI_DONE = "Get", "DONE"
OWNER, STRANGER, SECRET = "ou_owner", "ou_stranger", "secret-x-9f8e7d"
MAX_WAIT = 30                    # 测试里 hook 自己的等待上限（真实 23 小时 50 分）

T = Path(tempfile.mkdtemp(prefix="feishu-away-test-"))
HOME = T / "home"
FA_HOME = HOME / ".feishu-away"
DF_HOME = HOME / ".devflow"
HOME.mkdir(parents=True)
ENV = {**os.environ, "HOME": str(HOME), "USERPROFILE": str(HOME), "FEISHU_AWAY_HOME": str(FA_HOME),
       "DEVFLOW_HOME": str(DF_HOME), "FEISHU_AWAY_NO_SPAWN": "1", "PYTHONIOENCODING": "utf-8",
       "FEISHU_AWAY_MAX_WAIT": str(MAX_WAIT), "FEISHU_AWAY_BRIDGE_GRACE": "3", "FEISHU_AWAY_BRIDGE_FRESH": "4",
       "FEISHU_AWAY_DOCTOR_ASSUME": DOCTOR_ASSUME}
ENV.pop("CLAUDE_PLUGIN_ROOT", None)
os.environ.update(ENV)

fails, outputs = [], []  # outputs：所有命令行、hook 输出和飞书收到的东西，最后查有没有泄露 Secret


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra!r}"[:400] if extra and not cond else ""))
    if not cond:
        fails.append(name)


def section(fn):
    """每个场景单独跑：插件还没写时 import 或调用失败，记成这一节 FAIL（红在“还没实现”），后面的节照跑。"""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        check(f"{fn.__name__}: 跑起来", False, f"{type(exc).__name__}: {exc}")
    finally:
        stop_bridge()
    return fn


def wait_until(cond, timeout=15, step=0.1):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(step)
    return cond()


_t0 = time.time()
subprocess.run([sys.executable, "-c", "pass"])
PY_START = time.time() - _t0  # 空跑一次 Python 的耗时，“1 秒内返回”从结果里扣掉它


# ---------- 驱动：命令行、hook、假飞书 ----------

def need(path):
    if not path.exists():  # 否则“不输出”的断言会在插件还没写时误过
        raise FileNotFoundError(path)


def cli(*args, timeout=30, plug=None, env=None, stdin=b""):
    script = (plug or PLUG) / CLI_REL
    need(script)
    r = subprocess.run([sys.executable, str(script), *args], input=stdin, capture_output=True, timeout=timeout,
                       env={**ENV, **(env or {})}, cwd=str(T))
    out = r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
    outputs.append(out)
    return r.returncode, out


def hook(mode, data, timeout=90, plug=None, env=None):
    """返回 (决定 JSON 或 {}, 用时秒)。约定：飞书这一路出错也退出 0、不输出决定；非 0 说明 hook 本身坏了。"""
    script = (plug or PLUG) / HOOK_REL
    need(script)
    t0 = time.time()
    r = subprocess.run([sys.executable, str(script), mode], input=json.dumps(data).encode(), capture_output=True,
                       timeout=timeout, env={**ENV, **(env or {})})
    dt = time.time() - t0
    if r.returncode != 0:
        raise RuntimeError(f"hook {mode} 退出码 {r.returncode}: {r.stderr.decode('utf-8', 'replace')[-300:]}")
    out = r.stdout.decode("utf-8", "replace").strip()
    outputs.append(out)
    return (json.loads(out) if out else {}), dt


def bg_hook(mode, data, **kw):
    """后台跑 hook，返回 (线程, 结果字典)：结果字典里 r = (决定, 用时)。"""
    holder = {}
    th = threading.Thread(target=lambda: holder.update(r=hook(mode, data, **kw)), daemon=True)
    th.start()
    return th, holder


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def configure(bound=True, chinese_only=False, app_id="cli_fa"):
    """setup 写出的 config.json 格式（design.md 3d）。"""
    write_json(FA_HOME / "config.json", {"app_id": app_id, "app_secret": SECRET, "machine": "测试机",
                                         "open_id": OWNER if bound else "", "owner_name": "张三" if bound else "",
                                         "chinese_only": chinese_only})


def project(name, git=True, devflow=False):
    p = T / "projects" / name
    (p / "sub").mkdir(parents=True, exist_ok=True)
    if git:
        (p / ".git").mkdir(exist_ok=True)
    if devflow:
        write_json(p / ".devflow" / "state.json", {"step": "5"})
    return p


def text_of(card) -> str:
    return json.dumps(card, ensure_ascii=False)


def decision(d):
    return ((d.get("hookSpecificOutput") or {}).get("decision") or {}).get("behavior")


def tree_state(root: Path) -> dict:
    """目录树快照：路径 → 内容哈希。前后一致说明这期间没人写过。"""
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): hashlib.sha1(p.read_bytes()).hexdigest() for p in root.rglob("*") if p.is_file()}


class FakeSender:
    """代替飞书开放平台：记下发出去的卡片、文字、改卡片、表情；fail_send 为真时发卡片报错（模拟飞书出错）。"""

    def __init__(self):
        self.cards, self.patches, self.texts, self.reacts = [], [], [], []
        self.fail_send = False

    def send_card(self, open_id, card, uuid):
        if self.fail_send:
            raise RuntimeError("飞书返回 99991663")
        self.cards.append({"to": open_id, "card": card, "rid": uuid, "mid": f"om_card{len(self.cards) + 1}"})
        outputs.append(text_of(card))
        return self.cards[-1]["mid"]

    def patch_card(self, message_id, card):
        self.patches.append((message_id, card))
        outputs.append(text_of(card))

    def send_text(self, open_id, text):
        self.texts.append((open_id, text))
        outputs.append(text)

    def add_reaction(self, message_id, emoji):
        self.reacts.append(("add", message_id, emoji))
        return f"r_{len(self.reacts)}"

    def delete_reaction(self, message_id, reaction_id):
        self.reacts.append(("del", message_id, reaction_id))


_bridge = None


class FakeBridge:
    """在测试进程里跑真的 Bridge（只把飞书换成 FakeSender），policy(card) 返回 (act, text, form) 时替用户点一下。"""

    def __init__(self, policy=None, clicker=OWNER):
        sys.path.insert(0, str(TOOLS))
        import feishu_away  # noqa: E402  插件没写时这里就红
        self.sender = FakeSender()
        self.bridge = feishu_away.Bridge(self.sender, json.loads((FA_HOME / "config.json").read_text(encoding="utf-8")))
        self.policy, self.clicker = policy, clicker
        self.handled, self.stopped, self.alive = set(), False, True
        self.lock = threading.Lock()  # 主线程的 on_text 和后台的 step 不同时进 Bridge
        self.t = threading.Thread(target=self.loop, daemon=True)

    def loop(self):
        while not self.stopped:
            with self.lock:
                if self.alive:
                    self.bridge.heartbeat(connected=True)
                    self.bridge.step()
                for i, c in enumerate(list(self.sender.cards)):
                    if i in self.handled or not self.policy:
                        continue
                    self.handled.add(i)
                    got = self.policy(c["card"])
                    if got:
                        act, text, form = got
                        self.bridge.on_click(self.clicker, c["rid"], act, {**(form or {}), F_TEXT: text})
            time.sleep(0.2)

    def text(self, who, text, mid):
        with self.lock:
            self.bridge.on_text(who, text, mid)

    def cards_with(self, s):
        return [c for c in self.sender.cards if s in text_of(c["card"])]

    def start(self):
        global _bridge
        _bridge = self
        self.t.start()
        time.sleep(0.5)
        return self


def stop_bridge():
    global _bridge
    if _bridge:
        _bridge.stopped = True
        _bridge.t.join(3)
        _bridge = None


def away_on(where):
    return cli("away", "on", "--project", str(where))


def reset_all():
    stop_bridge()
    shutil.rmtree(FA_HOME, ignore_errors=True)
    shutil.rmtree(DF_HOME, ignore_errors=True)


def perm_event(where, session="s1", cmd="npm test -- --token=abcdefSECRET123"):
    return {"hook_event_name": "PermissionRequest", "session_id": session, "cwd": str(where),
            "tool_name": "Bash", "tool_input": {"command": cmd}}


def question_event(where, qs, session="s1"):
    return {"hook_event_name": "PreToolUse", "session_id": session, "cwd": str(where), "tool_name": "AskUserQuestion",
            "tool_input": {"questions": qs}}


def stop_event(where, said="做完了第一步。下一步要不要接着做第二步？", session="s1", **kw):
    return {"hook_event_name": "Stop", "session_id": session, "cwd": str(where), "last_assistant_message": said,
            "stop_hook_active": False, "background_tasks": [], **kw}


def prompt_event(where, text, session="s1"):
    return {"hook_event_name": "UserPromptSubmit", "session_id": session, "cwd": str(where), "prompt": text}


def start_event(where, session="s1"):
    return {"hook_event_name": "SessionStart", "session_id": session, "cwd": str(where), "source": "startup"}


def fail_event(where, error="rate_limit", msg="You've hit your usage limit · resets 3pm (Asia/Shanghai)"):
    return {"hook_event_name": "StopFailure", "session_id": "s1", "cwd": str(where), "error": error,
            "last_assistant_message": msg}


def fast(dt):
    """不走飞书时的“1 秒内返回”，扣掉 Python 启动本身的耗时。"""
    return dt - PY_START < 1.0


QS = [{"question": "导出用什么格式？", "header": "格式", "multiSelect": False,
       "options": [{"label": "CSV（推荐）", "description": "最简单"}, {"label": "Excel", "description": "带格式"}]},
      {"question": "要导出哪些列？", "header": "列", "multiSelect": True,
       "options": [{"label": "名字", "description": ""}, {"label": "金额", "description": ""}, {"label": "日期", "description": ""}]}]
EN_Q = [{"question": "Which format should I export?", "header": "Format", "multiSelect": False,
         "options": [{"label": "CSV (Recommended)", "description": "simplest option for most users"},
                     {"label": "Excel", "description": "keeps formatting and column widths"}]}]
EN_SAID = "Finished step one. All tests pass and the build is green. Should I continue with step two now?"


def doctor_items(**env):
    code, out = cli(*DOCTOR, env=env or None)
    data = json.loads(out[out.index("{"):]) if "{" in out else {}
    return code, {i["id"]: i for i in data.get("items") or []}, out


# ---------- R-001 离开模式开关 ----------

@section
def t_r001_away_switch():
    reset_all()
    a = project("alpha")
    code, out = away_on(a)
    check("T-R001-1 没配置时 away on 不打开、提示 setup", code != 0 and "setup" in out, out)
    configure(bound=False)
    code, out = away_on(a)
    check("T-R001-1 没绑定时 away on 不打开、提示 setup", code != 0 and "setup" in out, out)
    configure()  # 补上绑定后，刚才那次 away on 不能悄悄生效
    fb = FakeBridge().start()
    d, dt = hook(M_PERM, perm_event(a))
    check("T-R001-1 没打开成功的 away on 事后补绑定也不生效（不发卡片、很快返回）", d == {} and fast(dt) and not fb.sender.cards, (d, dt))
    code, out = away_on(a / "sub")
    check("T-R001-1 away on 成功", code == 0, out)
    check("T-R001-1 发一张“离开模式已开启”通知", wait_until(lambda: len(fb.cards_with("离开模式已开启")) == 1))
    card = text_of(fb.cards_with("离开模式已开启")[0]["card"]) if fb.cards_with("离开模式已开启") else ""
    check("T-R001-1 项目栏是 git 根的名字（alpha），不是子目录、不是完整路径", "alpha" in card and str(a) not in card and "sub" not in card, card)
    n = len(fb.sender.cards)
    fb.text(OWNER, "回来", "om_t1")
    d, dt = hook(M_PERM, perm_event(a))
    check("T-R001-1 飞书发“回来”后授权不走飞书（不发卡片、很快返回）", d == {} and fast(dt) and len(fb.sender.cards) == n, (d, dt))
    # 回到电脑 → away off → away on：here 清空，A 重新走飞书
    away_on(a)
    hook(M_PROMPT, prompt_event(a, "我回来了"))
    cli("away", "off")
    n = len(fb.sender.cards)
    d, dt = hook(M_PERM, perm_event(a, session="s2"))
    check("T-R001-1 away off 后不走飞书", d == {} and fast(dt) and len(fb.sender.cards) == n, (d, dt))
    away_on(a)
    fb.policy = lambda card: (A_ALLOW, "", {}) if "npm test" in text_of(card) else None
    d, _ = hook(M_PERM, perm_event(a, session="s3"))
    check("T-R001-1 重开离开模式清空“已回到电脑” → A 重新走飞书", decision(d) == "allow", d)
    nogit = project("nogit", git=False)
    n = len(fb.cards_with("离开模式已开启"))
    away_on(nogit / "sub")
    check("T-R001-1 没有 git 的目录用会话目录本身当项目名",
          wait_until(lambda: len(fb.cards_with("离开模式已开启")) > n) and '"sub"' in text_of(fb.cards_with("离开模式已开启")[-1]["card"]))


# ---------- R-002 授权 ----------

@section
def t_r002_permission():
    reset_all()
    a, b = project("alpha"), project("beta")
    configure()
    fb = FakeBridge(policy=lambda card: (A_ALLOW, "", {}) if "npm test" in text_of(card) else None).start()
    away_on(a)
    d, _ = hook(M_PERM, perm_event(a))
    check("T-R002-1 点允许 → PermissionRequest allow", decision(d) == "allow", d)
    sent = fb.cards_with("npm test")
    check("T-R014-1 卡片正文遮掉令牌", sent and "abcdefSECRET123" not in text_of(sent[0]["card"]))
    fb.policy = lambda card: (A_DENY, "先别跑测试，先改文档", {}) if "npm test" in text_of(card) else None
    d, _ = hook(M_PERM, perm_event(a, session="s2"))
    msg = ((d.get("hookSpecificOutput") or {}).get("decision") or {}).get("message", "")
    check("T-R002-1 点拒绝 → deny 并带原因、叫它别绕过", decision(d) == "deny" and "先改文档" in msg and "绕" in msg, d)
    fb.policy = lambda card: (A_LOCAL, "", {}) if "npm test" in text_of(card) else None
    d, dt = hook(M_PERM, perm_event(a, session="s3"))
    check("T-R002-1 点回电脑处理 → 不输出，而且不是等超时", d == {} and dt < MAX_WAIT / 2, (d, dt))
    n = len(fb.sender.cards)
    d, dt = hook(M_PERM, perm_event(a, session="s4"))
    check("T-R006-1 卡片上点回电脑处理后，A 改回电脑（不发卡片、很快返回）", d == {} and fast(dt) and len(fb.sender.cards) == n, (d, dt))
    fb.policy = lambda card: (A_ALLOW, "", {}) if "npm test" in text_of(card) else None
    d, _ = hook(M_PERM, perm_event(b, session="s5"))
    check("T-R006-1 B 照旧发飞书", decision(d) == "allow", d)


@section
def t_r002_fast_paths():
    reset_all()
    a = project("alpha")
    d, dt = hook(M_PERM, perm_event(a))
    check("T-R002-2 没配置：不输出、1 秒内返回", d == {} and fast(dt), (d, dt))
    configure(bound=False)
    d, dt = hook(M_PERM, perm_event(a))
    check("T-R002-2 没绑定：不输出、1 秒内返回", d == {} and fast(dt), (d, dt))
    configure()
    fb = FakeBridge().start()
    d, dt = hook(M_PERM, perm_event(a))
    check("T-R002-2 离开模式关：不输出、1 秒内返回、不发卡片", d == {} and fast(dt) and not fb.sender.cards, (d, dt))
    away_on(a)
    fb.alive = False  # 飞书桥停了，等心跳过期（测试里新鲜窗口 4 秒），FEISHU_AWAY_NO_SPAWN 下也拉不起
    time.sleep(5)
    n = len(fb.sender.cards)
    d, dt = hook(M_PERM, perm_event(a), timeout=40)
    check("T-R002-2 飞书桥拉不起：不输出、12 秒左右退回、不发卡片", d == {} and dt < 12 + PY_START + 2 and len(fb.sender.cards) == n, (d, dt))


@section
def t_r002_bridge_dies():
    reset_all()
    a = project("alpha")
    configure()
    fb = FakeBridge().start()  # 不点
    away_on(a)
    th, h = bg_hook(M_PERM, perm_event(a))
    check("T-R002-3 授权卡片发出", wait_until(lambda: fb.cards_with("npm test")))
    t_dead = time.time()
    fb.alive = False  # 心跳停了（飞书桥挂掉）
    th.join(MAX_WAIT + 30)
    d, dt = h.get("r", ({"x": 1}, 999))
    waited = time.time() - t_dead
    check("T-R002-3 等卡片时飞书桥挂了 → 心跳过期 + 宽限后退回（远早于等待上限）", d == {} and waited < 4 + 3 + 4 and dt < MAX_WAIT - 5, (d, waited))


@section
def t_r002_max_wait_and_send_fail():
    reset_all()
    a = project("alpha")
    configure()
    fb = FakeBridge().start()  # 一直在，但没人点
    away_on(a)
    d, dt = hook(M_PERM, perm_event(a), env={"FEISHU_AWAY_MAX_WAIT": "5"})
    mid = (fb.cards_with("npm test") or [{"mid": "?"}])[0]["mid"]
    check("T-R002-3 到了 hook 自己的等待上限 → 主动退回（不早于上限）", d == {} and 5 - 0.5 <= dt < 5 + PY_START + 4, (d, dt))
    check("T-R002-3 这张卡片被改成已失效", wait_until(lambda: any(p[0] == mid and "失效" in text_of(p[1]) for p in fb.sender.patches)))
    fb.sender.fail_send = True
    d, dt = hook(M_PERM, perm_event(a, session="s2"), timeout=60)
    check("T-R014-1 发卡片失败 → 退回电脑（不输出，远早于等待上限）", d == {} and dt < MAX_WAIT / 2, (d, dt))
    fb.sender.fail_send = False
    (FA_HOME / "config.json").write_text("{坏掉的 json", encoding="utf-8")
    d, dt = hook(M_PERM, perm_event(a, session="s3"))
    check("T-R014-1 配置文件坏了 → 退出码 0、不输出、很快返回", d == {} and fast(dt), (d, dt))


# ---------- R-003 选择题 ----------

@section
def t_r003_question():
    reset_all()
    a = project("alpha")
    configure()
    fb = FakeBridge(policy=lambda card: (A_ANSWER, "列再加个备注", {F_Q.format(0): "Excel", F_Q.format(1): ["名字", "金额"]})
                    if "导出用什么格式" in text_of(card) else None).start()
    away_on(a)
    d, _ = hook(M_QUESTION, question_event(a, QS))
    hso = d.get("hookSpecificOutput") or {}
    ans = (hso.get("updatedInput") or {}).get("answers") or {}
    check("T-R003-1 选择题提交后 allow 并填好答案", hso.get("permissionDecision") == "allow", d)
    check("T-R003-1 单选答案", ans.get("导出用什么格式？", "").startswith("Excel"), ans)
    check("T-R003-1 多选答案两项都在、没选的不在",
          all(x in ans.get("要导出哪些列？", "") for x in ("名字", "金额")) and "日期" not in ans.get("要导出哪些列？", ""), ans)
    check("T-R003-1 补充框的话带上", "备注" in json.dumps(ans, ensure_ascii=False), ans)
    card = (fb.cards_with("导出用什么格式") or [{"card": {}}])[0]["card"]
    s = text_of(card)
    # 飞书卡片 2.0：单选下拉 select_static 的 initial_option 是默认值；多选是 multi_select_static
    check("T-R003-1 第一题默认选中推荐项", '"initial_option": "CSV（推荐）"' in s, s[:300])
    check("T-R003-1 第二题是多选组件", "multi_select_static" in s, s[:300])


# ---------- R-004 停下等回复 ----------

@section
def t_r004_stop():
    reset_all()
    a = project("alpha")
    configure()
    fb = FakeBridge(policy=lambda card: (A_REPLY, "接着做第二步，顺便补测试", {}) if "下一步要不要" in text_of(card) else None).start()
    away_on(a)
    d, _ = hook(M_STOP, stop_event(a))
    check("T-R004-1 回复后 block 并把话带给 Claude", d.get("decision") == "block" and "补测试" in d.get("reason", ""), d)
    fb.policy = lambda card: (A_GO, "", {}) if "下一步要不要" in text_of(card) else None
    d, _ = hook(M_STOP, stop_event(a, session="s1g"))
    check("T-R004-1 点按你推荐的做 → block 并叫它按推荐做", d.get("decision") == "block" and "推荐" in d.get("reason", ""), d)
    fb.policy = lambda card: (A_END, "", {}) if "下一步要不要" in text_of(card) else None
    d, dt = hook(M_STOP, stop_event(a, session="s2"))
    check("T-R004-1 点结束对话 → 放行，而且不是等超时", d.get("decision") != "block" and dt < MAX_WAIT / 2, (d, dt))
    n = len(fb.sender.cards)
    d, dt = hook(M_STOP, stop_event(a, session="s3", background_tasks=[{"type": "agent", "status": "running"}]))
    check("T-R004-1 在等后台子代理 → 不发卡片、很快放行", d == {} and fast(dt) and len(fb.sender.cards) == n, (d, dt))


@section
def t_r004_chat_typing():
    reset_all()
    a, b = project("alpha"), project("beta")
    configure()
    fb = FakeBridge().start()
    away_on(a)
    fb.text(OWNER, "随便说一句", "om_c0")
    check("T-R004-2 没有在等的卡片 → 回帮助文字（离开 / 回来 / 状态）",
          wait_until(lambda: any("状态" in t[1] and "回来" in t[1] and "离开" in t[1] for t in fb.sender.texts)), fb.sender.texts)
    th, h = bg_hook(M_STOP, stop_event(a))
    wait_until(lambda: fb.cards_with("下一步要不要"))
    fb.text(OWNER, "聊天里直接回：按方案 B 做", "om_c1")
    th.join(30)
    d = h.get("r", ({}, 0))[0]
    check("T-R004-2 恰好一张在等 → 打字等同发送", d.get("decision") == "block" and "方案 B" in d.get("reason", ""), d)
    check("T-R007-1 聊天打字的回复，“已读”表情加在那条消息上",
          wait_until(lambda: ("add", "om_c1", EMOJI_READ) in fb.sender.reacts), fb.sender.reacts)
    t1, h1 = bg_hook(M_STOP, stop_event(a, said="A 做完了。要继续吗？", session="sa"))
    t2, h2 = bg_hook(M_STOP, stop_event(b, said="B 做完了。要继续吗？", session="sb"))
    wait_until(lambda: len(fb.cards_with("做完了。要继续吗")) == 2)
    before = len(fb.sender.texts)
    fb.text(OWNER, "这句话该给谁", "om_c2")
    check("T-R004-2 两张在等 → 提示“有几处在等你回复”，不是帮助文字",
          wait_until(lambda: any("几处在等你回复" in t[1] and "离开" not in t[1] for t in fb.sender.texts[before:])),
          fb.sender.texts[before:])
    fb.text(OWNER, "回来", "om_c3")  # 收尾：让两个 hook 退回
    t1.join(30)
    t2.join(30)
    got = [x.get("r", ({}, 0))[0] for x in (h1, h2)]
    check("T-R004-2 两个 hook 都没收到那句话", all("该给谁" not in (g.get("reason") or "") for g in got), got)


# ---------- R-005 额度用完、出错 ----------

@section
def t_r005_stop_failure():
    reset_all()
    a = project("alpha")
    configure()
    fb = FakeBridge().start()
    away_on(a)
    wait_until(lambda: fb.cards_with("离开模式已开启"))
    n = len(fb.sender.cards)
    d, dt = hook(M_FAIL, fail_event(a))
    check("T-R005-1 额度用完 → 几秒内返回（不等）", dt < 5 + PY_START, dt)
    check("T-R005-1 恰好发一张通知", wait_until(lambda: len(fb.sender.cards) == n + 1) and len(fb.sender.cards) == n + 1)
    card = text_of(fb.sender.cards[-1]["card"]) if len(fb.sender.cards) > n else ""
    check("T-R005-1 通知写明额度和几点重置", "额度" in card and "3pm" in card, card[:300])
    check("T-R005-1 通知只看不点（没有按钮）", '"button"' not in card, card[:300])
    n = len(fb.sender.cards)
    hook(M_FAIL, fail_event(a, error="server_error", msg="API Error: 500"))
    check("T-R005-1 API 出错也发一张通知", wait_until(lambda: len(fb.sender.cards) == n + 1))


# ---------- R-006 按项目回到电脑 ----------

@section
def t_r006_back_at_computer():
    reset_all()
    a, b = project("alpha"), project("beta")
    configure()
    fb = FakeBridge(policy=lambda card: (A_ALLOW, "", {}) if "npm test" in text_of(card) else None).start()
    away_on(a)
    hook(M_PROMPT, prompt_event(a / "sub", "<task-notification>后台任务做完了</task-notification>"))
    d, _ = hook(M_PERM, perm_event(a))
    check("T-R006-1 代投消息不算回到电脑", decision(d) == "allow", d)
    hook(M_PROMPT, prompt_event(a, f"{CMD_MARK} 开离开模式"))
    d, _ = hook(M_PERM, perm_event(a, session="s1b"))
    check("T-R006-1 /feishu-away:away 命令本身不算回到电脑", decision(d) == "allow", d)
    hook(M_PROMPT, prompt_event(a / "sub", "我回来了，看下进度"))
    n = len(fb.sender.cards)
    d, dt = hook(M_PERM, perm_event(a, session="s2"))
    check("T-R006-1 在 A 的子目录会话里打字 → A（git 根）改回电脑", d == {} and fast(dt) and len(fb.sender.cards) == n, (d, dt))
    d, _ = hook(M_PERM, perm_event(b, session="s3"))
    check("T-R006-1 B 照旧发飞书", decision(d) == "allow", d)


# ---------- R-007 表情回执 ----------

@section
def t_r007_ack():
    reset_all()
    a = project("alpha")
    configure(chinese_only=True)
    fb = FakeBridge(policy=lambda card: (A_REPLY, "接着做", {}) if "下一步要不要" in text_of(card) else None).start()
    away_on(a)
    hook(M_STOP, stop_event(a))
    mid = (fb.cards_with("下一步要不要") or [{"mid": "?"}])[0]["mid"]
    check("T-R007-1 卡片上回复 → “已读”加在这张卡片上", wait_until(lambda: ("add", mid, EMOJI_READ) in fb.sender.reacts), fb.sender.reacts)
    fb.policy = None
    # 这一轮被中文检查拦回去（英文结束语）：不算做完，不能换“完成”
    d, _ = hook(M_STOP, stop_event(a, said=EN_SAID))
    time.sleep(1.5)
    check("T-R007-1 被检查拦回去的那次不算完成（没有“完成”表情）",
          d.get("decision") == "block" and not any(r[0] == "add" and r[2] == EMOJI_DONE for r in fb.sender.reacts), (d, fb.sender.reacts))
    th, h = bg_hook(M_STOP, stop_event(a, said="第二步做完了。"))
    check("T-R007-1 这一轮正常结束 → 同一张卡片换成“完成”",
          wait_until(lambda: ("add", mid, EMOJI_DONE) in fb.sender.reacts and any(r[0] == "del" and r[1] == mid for r in fb.sender.reacts)),
          fb.sender.reacts)
    fb.text(OWNER, "回来", "om_x")
    th.join(30)


# ---------- R-008 配置向导、绑定 ----------

@section
def t_r008_binding():
    reset_all()
    configure(bound=False)
    fb = FakeBridge().start()
    fb.text(OWNER, "你好", "om_b1")
    fb.text(STRANGER, "你好，我也来", "om_b2")
    wait_until(lambda: len(fb.sender.texts) >= 2)
    code, out = cli("status")
    check("T-R008-1 绑定后 status 显示绑定的人", "已绑定" in out and OWNER in out, out)
    check("T-R008-1 绑定后别人再发消息不改绑定", STRANGER not in out, out)
    if os.name != "nt":
        mode = (FA_HOME / "config.json").stat().st_mode & 0o777
        check("T-R014-1 绑定后 config.json 仍是 600", mode == 0o600, oct(mode))
    code, out = cli("setup", "--rebind")
    code2, out2 = cli("status")
    check("T-R008-1 可以重新绑定（--rebind 后回到“还没绑定”）", code == 0 and "还没绑定" in out2, (out, out2))
    code, out = cli("setup", "--print-command")
    check("T-R008-1 setup 打印的命令带解释器绝对路径", code == 0 and sys.executable in out, out)
    line = next((l.strip() for l in out.splitlines() if sys.executable in l), "")
    shell = (["powershell", "-NoProfile", "-Command", "& " + line] if os.name == "nt"
             else ["zsh" if shutil.which("zsh") else "sh", "-c", line])
    r = subprocess.run(shell, input=f"cli_new\n{SECRET}\n测试机2\nfeishu\nn\n".encode(), capture_output=True, timeout=60,
                       env={**ENV, "FEISHU_AWAY_SECRET_STDIN": "1"})
    cfg = json.loads((FA_HOME / "config.json").read_text(encoding="utf-8")) if (FA_HOME / "config.json").exists() else {}
    check("T-R008-1 打印的命令在本机 shell 里能直接跑，写进新的应用 ID", r.returncode == 0 and cfg.get("app_id") == "cli_new",
          r.stderr.decode("utf-8", "replace")[-300:])
    outputs.append(r.stdout.decode("utf-8", "replace"))


@section
def t_r014_stranger_click():
    reset_all()
    a = project("alpha")
    configure()
    fb = FakeBridge(policy=lambda card: (A_ALLOW, "", {}) if "npm test" in text_of(card) else None, clicker=STRANGER).start()
    away_on(a)
    th, h = bg_hook(M_PERM, perm_event(a))
    wait_until(lambda: fb.cards_with("npm test"))
    time.sleep(2)
    check("T-R014-1 不是绑定的人点 → 不算数（hook 还在等）", th.is_alive())
    fb.text(OWNER, "回来", "om_x")
    th.join(30)
    d = h.get("r", ({"x": 1}, 0))[0]
    check("T-R014-1 最后没有被陌生人放行", decision(d) != "allow", d)


# ---------- R-009 和 devflow 共存 ----------

def fake_devflow(on=True, fresh=True, app_id="cli_df", bound=True, here=None):
    """devflow 装着、它的离开模式文件长这样（devflow 0.8.x 的 ~/.devflow/feishu/）。“装了 devflow”的依据按 design.md 定后在这里补。"""
    write_json(DF_HOME / "feishu" / "config.json", {"app_id": app_id, "app_secret": "s", "open_id": "ou_df" if bound else ""})
    write_json(DF_HOME / "feishu" / "away.json", {"on": on, "at": time.time(), "by": "test", "project": "x", "here": here or {}})
    write_json(DF_HOME / "feishu" / "bridge.json", {"pid": 1, "beat": time.time() - (0 if fresh else 600), "connected": True})


def devflow_key(where: Path) -> str:
    path = os.path.normcase(str(where.resolve()))
    return "p-" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:12]


@section
def t_r009_devflow():
    reset_all()
    plain, dfp = project("plain"), project("dfproj", devflow=True)
    configure()
    fb = FakeBridge(policy=lambda card: (A_ALLOW, "", {}) if "npm test" in text_of(card) else None).start()
    away_on(plain)
    fake_devflow(on=False)
    wait_until(lambda: fb.cards_with("离开模式已开启"))
    n = len(fb.sender.cards)
    d1, _ = hook(M_PERM, perm_event(dfp))
    d2, _ = hook(M_QUESTION, question_event(dfp, QS))
    d3, _ = hook(M_STOP, stop_event(dfp))
    d4, _ = hook(M_FAIL, fail_event(dfp))
    time.sleep(1)
    check("T-R009-1 devflow 项目里四类都让给 devflow（本插件不发、不输出）",
          d1 == {} and d2 == {} and d3.get("decision") != "block" and d4 == {} and len(fb.sender.cards) == n, (d1, d2, d3, d4))
    fake_devflow(on=True, fresh=True)
    d, dt = hook(M_PERM, perm_event(plain))
    check("T-R009-1 普通项目、devflow 开着能发 → 让路", d == {} and fast(dt), (d, dt))
    fake_devflow(on=True, fresh=True, here={devflow_key(plain): {"name": "plain", "at": time.time()}})
    d, _ = hook(M_PERM, perm_event(plain, session="s8"))
    check("T-R009-1 普通项目在 devflow 的“已回到电脑”里 → 本插件发", decision(d) == "allow", d)
    fake_devflow(on=True, fresh=False)
    d, _ = hook(M_PERM, perm_event(plain, session="s9"))
    check("T-R009-1 devflow 开着但飞书桥心跳过期 → 本插件兜底发", decision(d) == "allow", d)
    fake_devflow(on=True, fresh=True, bound=False)
    before = tree_state(DF_HOME)
    d, _ = hook(M_PERM, perm_event(plain, session="s10"))
    check("T-R009-1 devflow 开着但没绑定 → 本插件兜底发", decision(d) == "allow", d)
    check("T-R013-1 本插件没有写 devflow 的任何文件", tree_state(DF_HOME) == before)
    fake_devflow(on=False, app_id="cli_fa")
    code, items, out = doctor_items()
    check("T-R009-1 两边 app_id 相同 → doctor 这一项失败", code != 0 and items.get("devflow_app", {}).get("ok") is False, out)
    fake_devflow(on=False, app_id="cli_df")
    code, items, out = doctor_items()
    check("T-R009-1 两边 app_id 不同 → doctor 这一项通过", items.get("devflow_app", {}).get("ok") is True, out)


# ---------- R-010 中文开关 ----------

@section
def t_r010_chinese():
    reset_all()
    a = project("alpha")
    configure(chinese_only=True)
    fb = FakeBridge(policy=lambda card: (A_REPLY, "好的收到", {}) if "Should I continue" in text_of(card) else None).start()
    away_on(a)
    d, _ = hook(M_QUESTION, question_event(a, EN_Q))
    check("T-R010-1 开关开：英文选择题被退回", (d.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny", d)
    wait_until(lambda: fb.cards_with("离开模式已开启"))
    n = len(fb.sender.cards)
    d, _ = hook(M_STOP, stop_event(a, said=EN_SAID))
    check("T-R010-1 开关开：英文结束语拦一次要求中文重写、不发卡片",
          d.get("decision") == "block" and "中文" in d.get("reason", "") and len(fb.sender.cards) == n, d)
    d, _ = hook(M_STOP, {**stop_event(a, said=EN_SAID), "stop_hook_active": True})
    check("T-R010-1 重写后再停：照发卡片，带回用户的回复（不死循环）",
          d.get("decision") == "block" and "好的收到" in d.get("reason", ""), d)
    # 被飞书回复拦回去接着做的那次停下（stop_hook_active=True）不算“已经拦过”：英文照样拦一次
    d, _ = hook(M_STOP, {**stop_event(a, said=EN_SAID), "stop_hook_active": True})
    check("T-R010-1 飞书回复后接着做、再停时英文照样拦一次", d.get("decision") == "block" and "中文" in d.get("reason", ""), d)
    stop_bridge()
    reset_all()
    configure(chinese_only=False)
    fb = FakeBridge(policy=lambda card: (A_ANSWER, "", {F_Q.format(0): "Excel"}) if "Which format" in text_of(card)
                    else ((A_REPLY, "ok", {}) if "Should I continue" in text_of(card) else None)).start()
    away_on(a)
    d, _ = hook(M_QUESTION, question_event(a, EN_Q))
    check("T-R010-1 开关关：英文选择题照发飞书并拿到答案",
          (d.get("hookSpecificOutput") or {}).get("permissionDecision") == "allow" and fb.cards_with("Which format"), d)
    d, _ = hook(M_STOP, stop_event(a, said=EN_SAID))
    check("T-R010-1 开关关：英文结束语照发卡片", d.get("decision") == "block" and "ok" in d.get("reason", ""), d)
    cli("away", "off")
    d, dt = hook(M_QUESTION, question_event(a, EN_Q))
    check("T-R010-1 开关关、在电脑上：英文选择题不拦", d == {} and fast(dt), (d, dt))


# ---------- R-011 Win + Mac 启动 ----------

def git_bash():
    """Claude Code 在 Windows 上用 Git Bash 跑 hook；找它的办法和 doctor 的 gitbash 项一样（不要 WSL 的 bash.exe）。"""
    cands = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH") or ""]
    g = shutil.which("git")
    if g:
        g = Path(g).resolve()
        cands += [str(g.parent.parent / "bin" / "bash.exe"), str(g.parent.parent.parent / "bin" / "bash.exe")]
    cands += [r"C:\Program Files\Git\bin\bash.exe"]
    return next((c for c in cands if c and Path(c).is_file()), "")


def run_hook_cmd(sh, command, plug_root, bindir, event):
    """像 Claude Code 一样跑 hooks.json 里的一条 command：sh -c，CLAUDE_PLUGIN_ROOT 设成插件目录，PATH 只有 bindir。"""
    env = {**ENV, "CLAUDE_PLUGIN_ROOT": str(plug_root)}
    if os.name == "nt":  # Git Bash 要 Windows 路径转成 /c/... 才能放进 PATH；它自己的 /usr/bin 不放（里面没有 python）
        b = str(bindir).replace("\\", "/")
        env["PATH"] = "/" + b[0].lower() + b[2:]
        env["MSYS2_PATH_TYPE"] = "strict"
    else:
        env["PATH"] = str(bindir)
    r = subprocess.run([sh, "-c", command], input=json.dumps(event).encode(), capture_output=True, timeout=60, env=env)
    out = r.stdout.decode("utf-8", "replace").strip()
    outputs.append(out)
    return r.returncode, out, r.stderr.decode("utf-8", "replace")


@section
def t_r011_launch():
    hooks = json.loads((PLUG / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    check("T-R011-1 六类事件都配了 hook",
          {"SessionStart", "PermissionRequest", "PreToolUse", "Stop", "StopFailure", "UserPromptSubmit"} <= set(hooks["hooks"]))
    pre = [g.get("matcher") for g in hooks["hooks"].get("PreToolUse", [])]
    check("T-R011-1 PreToolUse 只匹配 AskUserQuestion", pre == ["AskUserQuestion"], pre)
    # 驱动层（design.md U4 定稿后补，用户 2026-12-12 单向门 Q3 同意改这条锁定测试）：
    # 用 Claude Code 跑 hook 的那个 shell（Windows 上 Git Bash，Mac 上 sh），只给一个临时 bin 目录当 PATH，
    # 里面放假的 python3 / python（转给本机解释器），真跑 hooks.json 里每条命令。
    sh = git_bash() if os.name == "nt" else "/bin/sh"
    check("T-R011-1 找得到跑 hook 的 shell（Windows 要 Git Bash）", bool(sh), sh)
    if not sh:
        return
    reset_all()
    a = project("alpha")
    real = sys.executable.replace("\\", "/")
    cases = {"只有 python3": {"python3": f'exec "{real}" "$@"'},
             "python3 是商店占位程序、真的是 python（Windows）": {"python3": 'echo "Python was not found" >&2; exit 49',
                                                         "python": f'exec "{real}" "$@"'},
             "只有 python": {"python": f'exec "{real}" "$@"'}}
    events = {"SessionStart": start_event(a), "PermissionRequest": perm_event(a), "PreToolUse": question_event(a, QS),
              "Stop": stop_event(a), "StopFailure": fail_event(a), "UserPromptSubmit": prompt_event(a, "hi")}
    for label, shims in cases.items():
        bindir = T / ("bin-" + str(abs(hash(label))))
        shutil.rmtree(bindir, ignore_errors=True)
        bindir.mkdir()
        for name, body in shims.items():
            p = bindir / name
            p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8", newline="\n")
            p.chmod(0o755)
        bad = []
        for ev, groups in hooks["hooks"].items():
            for g in groups:
                for h in g["hooks"]:
                    code, out, err = run_hook_cmd(sh, h["command"], PLUG, bindir, events[ev])
                    ok = code == 0 and (not out or isinstance(json.loads(out), dict))
                    if ev == "SessionStart":  # 真起来了的证据：会话开始会提示 doctor
                        ok = ok and "/feishu-away:doctor" in out
                    if not ok:
                        bad.append((ev, code, out[:100], err[-200:]))
        check(f"T-R011-1 {label}：六类 hook 都起得来、退出码 0", not bad, bad)
    # 插件升级后旧缓存被清：脚本不在时退出码必须是 0（Python 打不开脚本会返回 2，Claude Code 会当成拦截，设计评审严重 1）
    gone = T / "no such plugin dir"
    code, out, err = run_hook_cmd(sh, hooks["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"], gone,
                                  T / ("bin-" + str(abs(hash("只有 python")))), events["UserPromptSubmit"])
    check("T-R011-1 插件目录没了（带空格的路径）→ 退出码 0、不输出", code == 0 and not out, (code, out, err))



# ---------- R-012 飞书桥换代、单实例 ----------

def plugin_copy(version):
    dst = T / f"plug-{version}"
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(PLUG, dst)
    pj = dst / ".claude-plugin" / "plugin.json"
    data = json.loads(pj.read_text(encoding="utf-8"))
    data["version"] = version
    pj.write_text(json.dumps(data), encoding="utf-8")
    return dst


@section
def t_r012_bridge():
    need(HOOK)
    reset_all()
    a = project("alpha")
    configure()
    spawn_log = T / "spawn.log"
    spawn_log.unlink(missing_ok=True)
    env = {"FEISHU_AWAY_NO_SPAWN": "", "FEISHU_AWAY_SPAWN_LOG": str(spawn_log)}  # 拉起飞书桥时只记一行，不真起进程
    ths = [bg_hook(M_START, start_event(a, session=f"s{i}"), env=env)[0] for i in range(8)]
    for t in ths:
        t.join(60)
    lines = spawn_log.read_text(encoding="utf-8").splitlines() if spawn_log.exists() else []
    check("T-R012-1 8 个会话同时开始 → 只拉起一个飞书桥", len(lines) == 1, lines)
    # 换代：旧版飞书桥在跑（--fake：不连飞书，只写心跳），新版插件的会话开始 → 旧的退出、拉起新版
    old = plugin_copy("0.0.1")
    p = subprocess.Popen([sys.executable, str(old / CLI_REL), "run", "--fake"], env=ENV,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    spawn_log.unlink(missing_ok=True)
    hook(M_START, start_event(a), env=env)
    try:
        p.wait(20)
        exited = True
    except subprocess.TimeoutExpired:
        p.kill()
        exited = False
    check("T-R012-1 旧版飞书桥被换掉（旧进程退出）", exited)
    check("T-R012-1 拉起了新版", wait_until(lambda: spawn_log.exists()) and len(spawn_log.read_text(encoding="utf-8").splitlines()) == 1)
    new = plugin_copy("99.0.0")
    p = subprocess.Popen([sys.executable, str(new / CLI_REL), "run", "--fake"], env=ENV,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    hook(M_START, start_event(a), env=env)
    time.sleep(2)
    check("T-R012-1 比自己新的飞书桥不被换掉（新旧会话同时开着不来回换）", p.poll() is None)
    p.kill()


# ---------- R-013 只写自己的目录 ----------

@section
def t_r013_project_dirs():
    need(HOOK)
    reset_all()
    a = project("clean")
    before = tree_state(a)
    configure()
    fb = FakeBridge(policy=lambda card: (A_ALLOW, "", {}) if "npm test" in text_of(card) else (A_REPLY, "好", {})).start()
    away_on(a)
    hook(M_START, start_event(a))
    hook(M_PROMPT, prompt_event(a, f"{CMD_MARK} 开"))
    hook(M_PERM, perm_event(a))
    hook(M_STOP, stop_event(a))
    check("T-R013-1 跑完一轮，项目目录一个文件都没多、没改", tree_state(a) == before, set(tree_state(a)) ^ set(before))
    check("T-R013-1 没有在临时 HOME 下建 .devflow", not DF_HOME.exists())


# ---------- R-014 Secret 不外泄 ----------

@section
def t_r014_secret():
    need(HOOK)
    check("T-R014-1 所有命令行输出、hook 输出、飞书收到的卡片和文字里都没有 App Secret",
          bool(outputs) and not any(SECRET in o for o in outputs))


# ---------- R-016 首次 doctor ----------

@section
def t_r016_doctor():
    reset_all()
    a = project("alpha")
    d, _ = hook(M_START, start_event(a))
    ctx = (d.get("hookSpecificOutput") or {}).get("additionalContext", "")
    check("T-R016-1 刚装好 → 会话开始提示运行 /feishu-away:doctor", "/feishu-away:doctor" in ctx, d)
    code, items, out = doctor_items()
    check("T-R016-1 没配置时 doctor 不通过，配置项给出 /feishu-away:setup",
          code != 0 and items.get("config", {}).get("ok") is False and "/feishu-away:setup" in items.get("config", {}).get("fix", ""), out)
    code, items, out = doctor_items(FEISHU_AWAY_DOCTOR_ASSUME="")
    bad = [k for k, v in items.items() if not v.get("ok") and not v.get("fix")]
    check("T-R016-1 每个没过的项都有修复办法", bool(items) and not bad, bad)
    configure()
    fb = FakeBridge().start()
    code, items, out = doctor_items()
    check("T-R016-1 配好且飞书桥在 → doctor 通过", code == 0, out)
    d, _ = hook(M_START, start_event(a, session="s2"))
    ctx = (d.get("hookSpecificOutput") or {}).get("additionalContext", "")
    check("T-R016-1 doctor 过了以后不再提示", "/feishu-away:doctor" not in ctx, d)
    newer = plugin_copy("99.0.0")
    d, _ = hook(M_START, start_event(a, session="s3"), plug=newer)
    ctx = (d.get("hookSpecificOutput") or {}).get("additionalContext", "")
    check("T-R016-1 插件升级后再提示一次", "/feishu-away:doctor" in ctx, d)


# ---------- R-017 卸载 ----------

@section
def t_r017_uninstall():
    reset_all()
    configure()
    tmp_plug = plugin_copy("0.1.0-uninstall")
    need(tmp_plug / CLI_REL)
    p = subprocess.Popen([sys.executable, str(tmp_plug / CLI_REL), "run", "--fake"], env=ENV,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(3)
    check("T-R017-1 飞书桥起来后在跑", p.poll() is None)
    shutil.rmtree(tmp_plug, ignore_errors=True)
    if (tmp_plug / CLI_REL).exists():  # Windows 上正被打开的文件可能删不掉：只删脚本本身
        (tmp_plug / CLI_REL).unlink()
    check("T-R017-1 脚本确实删掉了", not (tmp_plug / CLI_REL).exists())
    try:
        p.wait(20)
        gone = True
    except subprocess.TimeoutExpired:
        p.kill()
        gone = False
    check("T-R017-1 飞书桥的脚本被删（插件卸载）→ 它自己退出", gone)


print()
print(f"{'全部通过' if not fails else f'{len(fails)} 项没过'}")
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if fails else 0)
