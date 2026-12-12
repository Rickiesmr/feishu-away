"""和 devflow 的离开模式共存（R-009）：回答“这件事该不该让给 devflow”。只读 devflow 的文件，一个字节都不写（R-013）。

为什么要整体让路（design.md「和 devflow 共存」、U6，用户 2026-12-12 确认）：Claude Code 对同一事件的多个 hook 并行跑，
多个 Stop / PermissionRequest 的决定怎么合并文档没写，不能靠“谁先返回”。所以同一件事只能一方处理：
1. devflow 在用、会话在 devflow 项目里 → 全部让给 devflow（它的 Stop 有测试全绿等检查、选择题有中文检查）；
2. 别的项目、devflow 会发 → 让路；
3. 别的项目、devflow 开着且已绑定、但飞书桥没在跑 → devflow 自己的 hook 会去拉起它的桥（最多 12 秒），
   先等一会儿（FEISHU_AWAY_DEVFLOW_GRACE，默认 15 秒）再看，还发不了才由本插件兜底，免得笔记本睡醒时两边各发一张；
4. devflow 在用、选择题不是以中文为主 → 不处理（devflow 的选择题 hook 一律退回非中文选择题，deny 优先合并，
   用户在手机上的回答会被丢掉）。
devflow 的判定照抄它的 find_root、where_of、wanted、bridge_ready（devflow 0.8.x）。
"""
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Literal

DEVFLOW_FRESH = 20  # devflow 的 BRIDGE_FRESH
Verdict = Literal["none", "yield", "starting"]


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def devflow_dir() -> Path:
    return Path(os.environ.get("DEVFLOW_HOME") or (Path.home() / ".devflow")) / "feishu"


def in_use() -> bool:
    """devflow 在用：用户设置的 enabledPlugins 里有 devflow 且为 true；明确为 false（停用了）就不算。
    enabledPlugins 里根本没有 devflow 时，看它的飞书配置在不在（老装法、或设置在别处）。"""
    settings = Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")) / "settings.json"
    enabled = (_load(settings) or {}).get("enabledPlugins") if isinstance(_load(settings), dict) else None
    if isinstance(enabled, dict):
        flags = [bool(v) for k, v in enabled.items() if str(k).split("@")[0] == "devflow"]
        if flags:
            return any(flags)
    return (devflow_dir() / "config.json").is_file()


def _machine_dir(d: str) -> bool:
    """这个 .devflow 是 devflow 放本机数据的目录（离开模式、飞书配置），不是项目：没有 state.json、有 feishu 子目录。
    devflow 只按“是不是家目录”判断；家目录换了（HOME 指到别处、测试）时真正的 ~/.devflow 会被当成项目，
    它下面所有项目都会整体让给 devflow。看目录本身更稳。"""
    return not os.path.isfile(os.path.join(d, "state.json")) and os.path.isdir(os.path.join(d, "feishu"))


def find_root(start):
    """devflow 的 find_root：往上找含 .devflow 目录的项目根；家目录下的 .devflow 没有 state.json 时不算，
    本机数据目录（_machine_dir）也不算。"""
    home = os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    cur = os.path.abspath(start or os.getcwd())
    while True:
        d = os.path.join(cur, ".devflow")
        if os.path.isdir(d) and not _machine_dir(d) and (os.path.normcase(cur) != home or os.path.isfile(os.path.join(d, "state.json"))):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def _key(root) -> str:
    path = os.path.normcase(str(Path(root).resolve()))
    return "p-" + hashlib.sha1(path.encode("utf-8")).hexdigest()[:12]


def _would_send(cwd) -> tuple:
    """(devflow 开着且已绑定, devflow 现在会发这件事)。照 devflow 的 wanted + bridge_ready。"""
    d = devflow_dir()
    away = _load(d / "away.json") or {}
    cfg = _load(d / "config.json") or {}
    on_and_bound = bool(away.get("on")) and bool(cfg.get("open_id")) and bool(cfg.get("app_id"))
    if not on_and_bound:
        return False, False
    key = _key(find_root(cwd) or os.path.abspath(cwd or os.getcwd()))
    if key in (away.get("here") or {}):
        return False, False  # 这个项目用户已在 devflow 那边回到电脑：devflow 不发，本插件照常
    b = _load(d / "bridge.json") or {}
    ready = time.time() - float(b.get("beat") or 0) < DEVFLOW_FRESH and bool(b.get("connected"))
    return True, ready


def verdict(cwd) -> Verdict:
    """none：本插件照常处理；yield：让给 devflow；starting：devflow 开着但飞书桥没连上，先等等再看（见 wait_devflow）。"""
    if not in_use():
        return "none"
    if find_root(cwd):
        return "yield"
    on, ready = _would_send(cwd)
    if ready:
        return "yield"
    return "starting" if on else "none"


def wait_devflow(cwd) -> bool:
    """规则 3：等 devflow 自己拉起它的飞书桥。等到了返回 True（让路），等不到 False（本插件兜底）。"""
    try:
        grace = float(os.environ.get("FEISHU_AWAY_DEVFLOW_GRACE") or 15)
    except ValueError:
        grace = 15
    end = time.time() + grace
    while time.time() < end:
        on, ready = _would_send(cwd)
        if ready:
            return True
        if not on:
            return False
        time.sleep(0.5)
    return False


def app_id():
    """devflow 的飞书应用 ID（doctor 查两边是不是同一个应用：长连接不广播，同一个应用两边会抢点击）。"""
    return (_load(devflow_dir() / "config.json") or {}).get("app_id") or ""
