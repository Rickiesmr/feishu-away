"""离开模式的本机文件协议：hook 和常驻飞书桥之间靠 ~/.feishu-away/ 下的文件交换“要用户点的事”和“用户点了什么”。

需求：R-001（开关）、R-002～R-007（请求、等待、表情）、R-006（按项目回到电脑）、R-012（拉起飞书桥、单实例、换代）、
R-013（只写自己的目录）、R-014（遮令牌、配置 600、出错退回电脑）。设计见 specs/001-feishu-away/design.md「命令与状态文件」。

为什么拆成两半（沿用 devflow D41）：hook 每次都是新进程，要快、只能用标准库；飞书长连接要常驻、要用 lark-oapi。
所以 hook 只读写这里的文件，飞书桥（feishu_away.py）负责发卡片、收点击。没配置、没开离开模式、飞书桥不在时，
这里的函数一律回答“不走飞书”，调用方照旧在电脑上问。

目录（FEISHU_AWAY_HOME 可换，测试用临时目录）：
    config.json          应用 ID、Secret、绑定的人、这台电脑的名字（setup 写；只有自己能读）
    away.json            离开模式开没开：{on, at, by, project, epoch}，只整体写（开 / 关时换 epoch）
    here/<项目键>.json    这个项目用户已回到电脑：{name, at, epoch}；epoch 和 away.json 不同的不算（开关一次自然失效）
    bridge.json          飞书桥的心跳；bridge.lock 是“正在拉起飞书桥”的独占锁；stop 是写给某个 pid 的停止指令
    interp.json          SessionStart hook 记下 hook 实际用的解释器（doctor 用）
    doctor.json          doctor 全过时记下插件版本（R-016）
    requests/<id>.json   一件要用户点的事（等的一方写）；<id>.beat 等的一方的心跳；<id>.cancel 它不等了
    sent/<id>.json       飞书桥发出去的卡片；answers/<id>.json 第一次有效点击（独占创建）
    acks/ done/ reacts/  “已读 → 完成”表情（R-007）
    continued-<会话>      被飞书回复拦回去接着做的标记（R-010 中文检查用）
并发写的约定（design.md「away.json 的并发写」「R-012 单实例和换代」）：每个文件一个主人或独占创建，没有多方读改写同一文件。
"""
import hashlib
import json
import os
import platform
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal, Optional

ROOT = Path(__file__).resolve().parents[1]           # 插件根；版本号从这里读，不靠 CLAUDE_PLUGIN_ROOT
PLUGIN_JSON = ROOT / ".claude-plugin" / "plugin.json"
BRIDGE_SCRIPT = Path(__file__).resolve().with_name("feishu_away.py")


def _env_num(name: str, default: float) -> float:
    """时限只允许测试用环境变量调短（design.md 3d），空串算没设。"""
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


BRIDGE_FRESH = _env_num("FEISHU_AWAY_BRIDGE_FRESH", 20)   # 飞书桥每秒写心跳；超过这么久没写就当它不在
BRIDGE_GRACE = _env_num("FEISHU_AWAY_BRIDGE_GRACE", 30)   # 等的过程中飞书桥不见了，再宽限这么久让它自己回来，然后退回电脑
MAX_WAIT = _env_num("FEISHU_AWAY_MAX_WAIT", 85800)        # hook 自己的等待上限 23 小时 50 分（hooks.json 的 timeout 是 24 小时，U8）
WAITER_FRESH = 30   # 等的一方每 5 秒写心跳；超过这么久没写，飞书桥把卡片改成失效（hook 被杀、会话关了）
BEAT_EVERY = 5
LOCK_STALE = 15     # 拉起飞书桥的锁过了这么久还没等到心跳，算过期（拉起失败）
BODY_LIMIT = 6000   # 卡片正文最多这么多字：飞书卡片上限 30 KB，手机上也看不完更长的

Kind = Literal["permission", "question", "reply", "notice"]
Act = Literal["allow", "deny", "local", "reply", "go", "end", "answer", "ok", "error"]


def base() -> Path:
    return Path(os.environ.get("FEISHU_AWAY_HOME") or (Path.home() / ".feishu-away"))


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def save(path: Path, data, private: bool = False) -> None:
    """先写临时文件再替换：别的进程读到的永远是完整文件。private 时临时文件一建出来就是 0600，
    Secret 不会有一刻对别人可读（设计评审建议 5）。Windows 上目标正被打开时替换会被拒，稍等重试。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    fd = os.open(str(tmp), os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600 if private else 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    if private:
        try:
            os.chmod(tmp, 0o600)  # 文件原来就存在时 os.open 不改权限；Windows 上无效，靠用户目录的权限
        except OSError:
            pass
    for i in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.05)


def remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


# ---------- 配置 ----------

def config() -> Optional[dict]:
    """解析好的配置；没有、解析失败、缺 App ID 或 Secret 时返回 None（当没配置，R-014）。"""
    c = load(base() / "config.json")
    return c if isinstance(c, dict) and c.get("app_id") and c.get("app_secret") else None


def save_config(c: dict) -> None:
    save(base() / "config.json", c, private=True)


def machine() -> str:
    return (config() or {}).get("machine") or platform.node() or "这台电脑"


def bound() -> bool:
    """配好了应用，也绑定了人（那个人给机器人发过一条消息）。"""
    return bool((config() or {}).get("open_id"))


def chinese_only() -> bool:
    return bool((config() or {}).get("chinese_only"))


def plugin_version() -> str:
    try:
        return str(json.loads(PLUGIN_JSON.read_text(encoding="utf-8-sig")).get("version") or "")
    except (OSError, ValueError):
        return ""


def ver(v) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))[:3]) or (0,)


# ---------- 项目（R-006：项目 = git 根，没有就是会话目录） ----------

def project_root(cwd) -> Path:
    """往上找含 .git 的目录；家目录本身不算（家目录是 dotfiles 仓库时，所有项目会被当成同一个）。"""
    cur = Path(cwd or os.getcwd()).resolve()
    home = Path.home().resolve()
    for p in [cur, *cur.parents]:
        if p == home:
            break
        if (p / ".git").exists():
            return p
    return cur


def project_key(root) -> str:
    path = os.path.normcase(str(Path(root).resolve()))
    return "p-" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:12]


def session_key(session_id: str) -> str:
    return "s-" + re.sub(r"[^\w.-]", "_", str(session_id or "x"))[:80]


# ---------- 离开模式（R-001、R-006） ----------

def away_info() -> dict:
    a = load(base() / "away.json")
    return a if isinstance(a, dict) else {}


def away_on() -> bool:
    return bool(away_info().get("on"))


def set_away(on: bool, by: str = "", project: str = "") -> None:
    """整台电脑的开关，只整体写。换 epoch：之前记的“已回到电脑”全部作废（重开离开模式时每个项目重新算）。"""
    save(base() / "away.json", {"on": bool(on), "at": time.time(), "by": by, "project": project,
                                 "epoch": secrets.token_hex(6)})


def _here_path(key: str) -> Path:
    return base() / "here" / f"{key}.json"


def is_here(key: str, info: Optional[dict] = None) -> bool:
    info = away_info() if info is None else info
    h = load(_here_path(key)) if key else None
    return isinstance(h, dict) and h.get("epoch") == info.get("epoch")


def away_for(key: str = "") -> bool:
    """离开模式对这个项目开着：整台电脑开着，用户没在这个项目里回到电脑（R-006）。"""
    info = away_info()
    return bool(info.get("on")) and not (key and is_here(key, info))


def mark_here(key: str, name: str) -> bool:
    """用户在这个项目的会话里发了消息（或在卡片上点了「回电脑处理」）：这个项目改回电脑上问，别的项目照旧发飞书。
    每个项目一个文件、覆盖写，不读改写 away.json：和飞书上发“回来”、别的项目同时记都不会互相覆盖。"""
    info = away_info()
    if not info.get("on") or not key or is_here(key, info):
        return False
    save(_here_path(key), {"name": name, "at": time.time(), "epoch": info.get("epoch")})
    return True


def here_names() -> list:
    info = away_info()
    d = base() / "here"
    if not info.get("on") or not d.is_dir():
        return []
    return [h.get("name") or "?" for h in (load(p) for p in sorted(d.glob("*.json")))
            if isinstance(h, dict) and h.get("epoch") == info.get("epoch")]


def wanted(key: str) -> bool:
    """这个项目要不要走飞书：离开模式对它开着，而且飞书配好、绑定了人。飞书桥在不在另说（ensure_bridge 去拉起）。"""
    return away_for(key) and bound()


def why_not_phone(key: str) -> str:
    """离开模式开着却发不了飞书的原因（写进 stderr，帮用户查）；不该走飞书或发得了时返回空。"""
    if not away_for(key):
        return ""
    if not config():
        return "离开模式开着，但这台电脑还没配飞书：运行 /feishu-away:setup"
    if not bound():
        return "离开模式开着，但还没在飞书上绑定：给这台电脑的机器人发一条消息"
    if not bridge_ready():
        err = bridge_info().get("error")
        return f"离开模式开着，但飞书桥没连上{'（' + err + '）' if err else ''}：看 {base() / 'bridge.log'}"
    return ""


# ---------- 飞书桥：心跳、拉起、换代（R-012） ----------

def bridge_info() -> dict:
    b = load(base() / "bridge.json")
    return b if isinstance(b, dict) else {}


def bridge_alive(b: Optional[dict] = None) -> bool:
    b = bridge_info() if b is None else b
    return time.time() - float(b.get("beat") or 0) < BRIDGE_FRESH


def bridge_ready() -> bool:
    b = bridge_info()
    return bridge_alive(b) and bool(b.get("connected"))


def bridge_outdated(b: Optional[dict] = None) -> bool:
    """在跑的飞书桥比这份代码旧。只认“比自己旧”：新旧两版会话同时开着时，旧会话不会把新飞书桥换回去。"""
    b = bridge_info() if b is None else b
    return bridge_alive(b) and ver(b.get("version")) < ver(plugin_version())


def _lock() -> Path:
    return base() / "bridge.lock"


def take_lock() -> bool:
    """独占创建拉起飞书桥的锁；几个 hook 同时来只有一个拿到。锁一直留到飞书桥第一次心跳（它删）或过期。
    过期时先改名到自己独有的名字再建：两个进程同时判定过期，只有一个改名成功，不会都去拉起（设计评审一般 4）。"""
    d = base()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    for _ in range(2):
        try:
            fd = os.open(str(_lock()), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "at": time.time()}, f)
            return True
        except FileExistsError:
            try:
                if time.time() - _lock().stat().st_mtime < LOCK_STALE:
                    return False
                grave = d / f"bridge.lock.{os.getpid()}"
                os.replace(_lock(), grave)
                remove(grave)
            except OSError:
                return False
    return False


def release_lock() -> None:
    remove(_lock())


def retire_old_bridge(wait_s: float = 10) -> bool:
    """让旧版飞书桥退出：stop 文件写它的 pid，飞书桥只认写给自己的（不会误停刚起来的新版）。返回是否让它退了。"""
    b = bridge_info()
    if not bridge_outdated(b):
        return False
    save(base() / "stop", {"pid": b.get("pid")})
    end = time.time() + wait_s
    while time.time() < end and bridge_alive():
        time.sleep(0.3)
    if bridge_alive():
        return False
    release_lock()  # 旧版退了：马上拉起新版，不等锁过期
    return True


def bridge_python() -> str:
    """飞书桥用哪个解释器：setup 记下的、装了 lark-oapi 的那个优先（hook 用的解释器可能没装，设计评审严重 2）。"""
    p = (config() or {}).get("bridge_python") or ""
    return p if p and Path(p).exists() else sys.executable


def spawn_bridge() -> None:
    """后台启动飞书桥，脱离 hook 的进程组（会话关掉不被一起杀）。FEISHU_AWAY_SPAWN_LOG 时只记一行（测试单实例用）。"""
    spawn_log = os.environ.get("FEISHU_AWAY_SPAWN_LOG")
    if spawn_log:
        with open(spawn_log, "a", encoding="utf-8") as f:
            f.write(f"{os.getpid()} {time.time()}\n")
        return
    log = open(base() / "bridge.log", "ab")
    args = [bridge_python(), str(BRIDGE_SCRIPT), "run"]
    try:
        if os.name == "nt":
            flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
            try:
                subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True,
                                 creationflags=flags | 0x01000000)  # CREATE_BREAKAWAY_FROM_JOB
            except OSError:
                subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True, creationflags=flags)
        else:
            subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True, start_new_session=True)
    finally:
        log.close()


def start_bridge() -> bool:
    """配好了就拉起飞书桥；在跑的是旧版先让它退出。已在跑、别人正在拉起时不动。返回是否拉起了。"""
    if not config() or os.environ.get("FEISHU_AWAY_NO_SPAWN"):
        return False
    retire_old_bridge()
    if bridge_alive() or not take_lock():
        return False
    try:
        spawn_bridge()
    except Exception:
        release_lock()  # 拉不起：马上放锁，下一个 hook 能再试
        raise
    return True


def ensure_bridge(wait_s: float = 12) -> bool:
    """要发卡片前确认飞书桥连上了；没在跑、或跑的是旧版就拉起新版，最多等 wait_s 秒。"""
    if bridge_ready() and not bridge_outdated():
        return True
    start_bridge()
    end = time.time() + wait_s
    while time.time() < end:
        if bridge_ready():
            return True
        time.sleep(0.3)
    return False


def stop_meant_for_me() -> bool:
    """飞书桥：stop 文件是不是写给自己的。"""
    s = load(base() / "stop")
    return isinstance(s, dict) and str(s.get("pid")) == str(os.getpid())


# ---------- 一件要用户点的事 ----------

def _req(rid: str) -> Path:
    return base() / "requests" / f"{rid}.json"


def _beat(rid: str) -> None:
    (base() / "requests" / f"{rid}.beat").write_text(str(time.time()), encoding="utf-8")


def new_request(kind: Kind, title: str, body: str, *, project: str = "", buttons=(), fields=(),
                notice: bool = False, extra=None, key: str = "") -> str:
    """登记一件要用户在飞书上点的事，飞书桥一秒内发出卡片。正文先遮掉口令、令牌：要发到飞书的服务器上（R-014）。
    buttons：[{"act", "text", "style", "need_text", "result"}]；fields：[{"name", "type": input/select, ...}]。
    key 是项目键：用户回到这个项目时卡片失效（R-006）。"""
    rid = time.strftime("%m%d-%H%M%S-") + secrets.token_hex(3)
    body = mask(body or "")
    if len(body) > BODY_LIMIT:
        body = body[:BODY_LIMIT] + "\n\n……（太长，后面省略；完整内容在电脑上看）"
    req = {"id": rid, "kind": kind, "created": time.time(), "machine": machine(), "project": project,
           "title": title, "body": body, "buttons": list(buttons), "fields": list(fields), "notice": notice, "pkey": key}
    req.update(extra or {})
    save(_req(rid), req)
    if not notice:
        _beat(rid)
    return rid


def answer_of(rid: str):
    return load(base() / "answers" / f"{rid}.json")


def cancel(rid: str, why: str) -> None:
    """等的一方不等了：飞书桥看到后马上把卡片改成“已失效”（不等等待心跳过期）。"""
    try:
        (base() / "requests" / f"{rid}.cancel").write_text(why, encoding="utf-8")
    except OSError:
        pass


def finish(rid: str) -> None:
    for suffix in (".json", ".beat"):
        remove(base() / "requests" / f"{rid}{suffix}")


def wait_answer(rid: str, key: str = "", poll: float = 0.5):
    """等用户在飞书上点。返回答案 {"act", "text", "form", "at"}；返回 None 表示这次不走飞书了，调用方照旧在电脑上问：
    点了“回电脑处理”、离开模式关了、用户回到这个项目、飞书桥停了（宽限后）、发送失败、到了等待上限。"""
    deadline = time.time() + MAX_WAIT
    last_beat, gone_since = 0.0, None
    while True:
        a = answer_of(rid)
        if a:
            finish(rid)
            return None if a.get("act") in ("local", "error") else a
        now = time.time()
        if now - last_beat >= BEAT_EVERY:
            _beat(rid)
            last_beat = now
        why = None
        if not away_on():
            why = "你回到电脑了，改在电脑上处理"
        elif not away_for(key):
            why = "你在电脑上这个项目里发了消息，改在电脑上处理"
        elif not bridge_alive():
            gone_since = gone_since or now
            if now - gone_since > BRIDGE_GRACE:
                why = "飞书桥停了，改在电脑上处理"
        else:
            gone_since = None
        if why is None and now > deadline:
            why = "等太久了，改在电脑上处理"
        if why:
            if answer_of(rid):  # 正好在这一刻点了：以点击为准
                continue
            cancel(rid, why)
            remove(base() / "requests" / f"{rid}.beat")
            return None
        time.sleep(poll)


def record_answer(rid: str, act: str, text: str = "", form=None, by: str = "") -> bool:
    """飞书桥记下第一次有效点击（独占创建：两次点击同时到只认一次）。已有答案、已不等、不存在时返回 False。"""
    if not _req(rid).exists() or (base() / "requests" / f"{rid}.cancel").exists():
        return False
    path = base() / "answers" / f"{rid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"act": act, "text": text, "form": form or {}, "at": time.time(), "by": by}, f, ensure_ascii=False)
    return True


def open_requests() -> list:
    d = base() / "requests"
    if not d.is_dir():
        return []
    return [r for r in (load(p) for p in sorted(d.glob("*.json"))) if isinstance(r, dict) and r.get("id")]


def waiter_fresh(rid: str) -> bool:
    try:
        return time.time() - (base() / "requests" / f"{rid}.beat").stat().st_mtime < WAITER_FRESH
    except OSError:
        return False


def cancelled(rid: str):
    try:
        return (base() / "requests" / f"{rid}.cancel").read_text(encoding="utf-8") or "已失效"
    except OSError:
        return None


# ---------- 表情回执（R-007）：用户写给 Claude 的话先标“已读”，这一轮正常结束再换“完成” ----------

def add_ack(key: str, message_id: str) -> None:
    """飞书桥：这条消息已标“已读”，等键为 key 的会话这一轮做完。只有飞书桥写 acks/。"""
    if not key or not message_id:
        return
    p = base() / "acks" / f"{key}.json"
    d = load(p) or {}
    save(p, {"messages": [m for m in d.get("messages") or [] if m != message_id] + [message_id], "at": time.time()})


def finish_acks(*keys) -> int:
    """hook：这一轮做完了，交给飞书桥换成“完成”（写成 done/ 下一个新文件，不和飞书桥抢同一个文件）。"""
    msgs = []
    for key in keys:
        p = base() / "acks" / f"{key}.json"
        d = load(p)
        if d:
            msgs += [m for m in d.get("messages") or [] if m not in msgs]
            remove(p)
    if msgs:
        save(base() / "done" / (time.strftime("%m%d-%H%M%S-") + secrets.token_hex(3) + ".json"),
             {"messages": msgs, "at": time.time()})
    return len(msgs)


# ---------- 遮掉口令（R-014），规则沿用 devflow ----------

SECRET_PATTERNS = [
    (re.compile(r"(?i)\b((?:authorization|proxy-authorization)\s*:\s*(?:bearer|basic|token)?\s*)[^\s'\"]+"), r"\1***"),
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1***"),
    (re.compile(r"(?i)((?:api[_-]?key|access[_-]?key|secret|token|password|passwd|pwd)[\w-]*\s*[=:]\s*)(['\"]?)[^\s'\"&,;]+"),
     r"\1\2***"),
    (re.compile(r"(?i)(--?(?:password|passwd|token|secret|api-?key|access-?key)[ =])(['\"]?)[^\s'\"]+"), r"\1\2***"),
    (re.compile(r"\b(sk-[A-Za-z0-9_-]{4})[A-Za-z0-9_-]{8,}"), r"\1***"),
    (re.compile(r"\b(gh[pousr]_)[A-Za-z0-9]{20,}"), r"\1***"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AKIA***"),
    (re.compile(r"(://[^:/\s@]+:)[^@/\s]+@"), r"\1***@"),
]


def mask(text: str) -> str:
    for pattern, repl in SECRET_PATTERNS:
        text = pattern.sub(repl, text)
    return text


# ---------- 把一次工具调用写成手机上看得懂的几行 ----------

CLIP_LINES, CLIP_CHARS, CLIP_TAIL = 15, 1500, 5


def clip(text: str) -> tuple:
    """返回 (截好的文字, 是否截断)。截断时留开头和最后几行，写明中间省了几行：危险的部分常在长命令末尾
    （设计评审一般 8：40 行 heredoc 第 30 行是 rm -rf，原来只给前 15 行）。"""
    text = str(text or "")
    rows = text.splitlines()
    if len(rows) <= CLIP_LINES and len(text) <= CLIP_CHARS:
        return text, False
    if len(rows) > CLIP_LINES:
        head, tail = rows[:CLIP_LINES - CLIP_TAIL], rows[-CLIP_TAIL:]
        mid = len(rows) - len(head) - len(tail)
        return "\n".join(head)[:CLIP_CHARS] + f"\n…（共 {len(rows)} 行，中间 {mid} 行没显示）…\n" + "\n".join(tail)[-600:], True
    return text[:CLIP_CHARS - 400] + f"\n…（共 {len(text)} 字，中间没显示）…\n" + text[-400:], True


def _code(text: str) -> tuple:
    body, cut = clip(text)
    return "```\n" + body.replace("```", "'''") + "\n```", cut


def describe_tool(tool: str, ti: dict, cwd: str = "") -> tuple:
    """返回 (卡片标题, 正文 Markdown)。只列做决定要看的：命令全文、改哪个文件、改了哪几行。
    内容被截断时标题加“⚠ 内容没显示全”，提醒回电脑看。"""
    ti = ti or {}

    def rel(p):
        try:
            r = os.path.relpath(p, cwd) if cwd and os.path.isabs(p) else p
        except ValueError:
            r = p
        return str(r).replace("\\", "/")

    cut = False
    if tool in ("Bash", "PowerShell"):
        code, cut = _code(ti.get("command", ""))
        title, body = f"授权：跑命令（{tool}）", (f"**{ti['description']}**\n" if ti.get("description") else "") + code
    elif tool in ("Edit", "MultiEdit", "Write", "NotebookEdit"):
        path = rel(ti.get("file_path") or ti.get("notebook_path") or "")
        if tool == "Write":
            code, cut = _code(ti.get("content", ""))
            title, body = "授权：写文件", f"**{path}**\n" + code
        elif tool == "MultiEdit":
            title, body = "授权：改文件", f"**{path}**，{len(ti.get('edits') or [])} 处改动"
        elif tool == "NotebookEdit":
            code, cut = _code(ti.get("new_source", ""))
            title, body = "授权：改笔记本", f"**{path}**\n" + code
        else:
            old, c1 = _code(ti.get("old_string", ""))
            new, c2 = _code(ti.get("new_string", ""))
            cut = c1 or c2
            title, body = "授权：改文件", f"**{path}**\n原来：\n{old}\n改成：\n{new}"
    elif tool == "ExitPlanMode":
        title, body = "批准计划", str(ti.get("plan") or "")
    elif tool in ("WebFetch", "WebSearch"):
        title, body = f"授权：{tool}", ti.get("url") or ti.get("query") or ""
    else:
        code, cut = _code(json.dumps(ti, ensure_ascii=False, indent=1))
        title, body = f"授权：{tool}", code
    if cut:
        title += " ⚠ 内容没显示全，建议回电脑看"
    return title, body


# ---------- 中文检查（R-010），规则沿用 devflow ----------

def mostly_chinese(text) -> bool:
    """以中文为主：去掉代码、链接后汉字够多（一个汉字约等于三个字母的信息量），或者短得看不出来。"""
    t = re.sub(r"```.*?```|`[^`]*`|https?://\S+", " ", str(text or ""), flags=re.S)
    cjk = len(re.findall(r"[一-鿿]", t))
    latin = len(re.findall(r"[A-Za-z]", t))
    return latin < 20 or cjk * 3 >= latin


# ---------- hook 实际用的解释器（设计评审严重 2） ----------

def record_interp() -> None:
    """SessionStart hook 记下自己用的解释器：doctor 查“hook 用的解释器”，不是跑 doctor 的那个。没变就不写。"""
    try:
        import importlib.util
        lark = importlib.util.find_spec("lark_oapi") is not None
    except Exception:
        lark = False
    info = {"python": sys.executable, "version": platform.python_version(), "lark": lark}
    old = load(base() / "interp.json") or {}
    if {k: old.get(k) for k in info} != info:
        save(base() / "interp.json", {**info, "at": time.time()})
