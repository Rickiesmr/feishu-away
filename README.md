<div align="center">

# feishu-away

**A Claude Code plugin. When you're away from your computer, permission prompts, multiple-choice questions and "waiting for your reply" stops become Feishu cards. You tap on your phone and Claude carries on.**

It is the away mode from [devflow](https://github.com/Rickiesmr/rickie-devflow), extracted for colleagues: no review desk or workflow gates, only "confirm it on Feishu". Everyone creates their own app in the company Feishu, and the App Secret is typed only into their own terminal. The hooks use the Python standard library only; the bridge keeps a `lark-oapi` long connection, so no public IP is needed.

![Claude Code](https://img.shields.io/badge/Claude_Code-plugin-D97757?style=flat&logo=claude&logoColor=white)
![Version](https://img.shields.io/badge/feishu--away-0.1.0-555555?style=flat)
![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?style=flat&logo=python&logoColor=white)
![Feishu](https://img.shields.io/badge/Feishu-custom_app-3370FF?style=flat)
![Windows](https://img.shields.io/badge/Windows-Git_Bash-0078D4?style=flat&logo=windows&logoColor=white)
![macOS](https://img.shields.io/badge/macOS-supported-000000?style=flat&logo=apple&logoColor=white)

[Overview](#-overview) · [How It Works](#-how-it-works) · [Quick Start](#-quick-start) · [With devflow](#-using-it-with-devflow) · [Security](#-security) · [Development](#-development) · [Status](#-status)

**English** · [简体中文](README.zh-CN.md)

</div>

> [!NOTE]
> **Built for a Chinese-speaking team.** The plugin talks to its users in Chinese, so the commands, the skill and the setup wizard are written in Chinese. The two READMEs are the only bilingual pages.
>
> The public repo is [Rickiesmr/feishu-away](https://github.com/Rickiesmr/feishu-away); anyone can install from it without logging in. The company keeps a private copy at `SANSTAR-SANGKEE-AI/feishu-away` with the same content.

## 📌 Overview

Claude Code stalls on a long task as soon as you walk away:
- it wants to run a command and waits for you to click "Allow";
- it isn't sure and asks you a multiple-choice question;
- it finished the turn and waits for your next instruction.

With away mode on, all three become Feishu cards. Claude waits in place until you tap on your phone, then carries on. If away mode is off, not set up, or Feishu fails in any way, everything is asked on the computer as usual, so the session never hangs.

| Card | When | What you can do on the phone |
|---|---|---|
| **Permission** | a command, file edit or other action that needs your OK | Allow / Deny, with an optional reason |
| **Question** | Claude asks a multiple-choice question | pick options, multi-select, add a note |
| **Your reply** | Claude stopped at the end of a turn | write the next step, or tap "do what you recommend" |
| **Notice** | usage limit reached, away mode switched | read only |

The rules:
- The switch covers the whole computer. Coming back is per project: send Claude a message in a project and that project goes back to asking on the computer; its waiting cards expire.
- A card accepts only the bound person and only the first tap, then shows the result.
- What you write to Claude gets a "read" reaction, replaced by "done" when the turn finishes normally.
- Sending the bot "离开" (away), "回来" (back) or "状态" (status) in Feishu works like the commands.

## ⚙ How It Works

```
  Claude Code session
        │  six hooks: SessionStart · PermissionRequest · PreToolUse(AskUserQuestion)
        │             Stop · StopFailure · UserPromptSubmit
        ▼
 ┌─ hook (new process each time, Python stdlib) ─────────────
 │ away on, project not back on the computer, bridge alive
 │   → write a request, wait for the answer
 │ otherwise print nothing: ask on the computer as usual
 └──┬──────────────────────────────────────────────────────
    │  ~/.feishu-away/  requests/ → answers/ · away.json · here/ · bridge.json
    ▼
 ┌─ bridge (background, lark-oapi long connection) ─────────
 │ sends cards, receives taps and chat messages, adds reactions
 │ heartbeat every second; accepts only the bound person
 │ exits by itself when the plugin is removed; replaced by a newer version
 └──┬──────────────────────────────────────────────────────
    ▼
  your own custom app in the company Feishu → your phone
```

- **How the hook starts Python.** `hooks.json` uses one sh line:
  - a missing script exits 0, so a cleared cache after an upgrade never blocks the session;
  - it uses `python3` if that runs, otherwise `python`, which avoids the Windows Store `python3` stub;
  - `exec` leaves no orphan process.

  That is why Windows needs Git for Windows.
- **How long it waits.** A hook waits at most 23 h 50 min. If the bridge disappears and isn't back within 30 seconds, it falls back to asking on the computer.
- **One app per computer.** A Feishu long connection doesn't broadcast. With two computers on one app, a tap lands on either one at random.

## 🚀 Quick Start

**Prerequisites**:
- Claude Code 2.1.78 or later;
- Python 3.8+ and the Feishu package `lark-oapi` (doctor tells you which interpreter to install it into);
- on Windows, [Git for Windows](https://git-scm.com/download/win).

**Install**, inside Claude Code:

```
/plugin marketplace add Rickiesmr/feishu-away
/plugin install feishu-away@feishu-away
```

Start a new session, check the machine, then set up Feishu:

```
/feishu-away:doctor      # Python, Git Bash, lark-oapi, Claude version, config, binding, bridge
/feishu-away:setup       # create the Feishu app, request text for the admin, Secret, binding, test card
```

> [!IMPORTANT]
> Publishing a custom app in a company Feishu usually needs an admin's approval; the wizard gives you the request text. Set the app's **availability to yourself only**. Type the App Secret only into your own terminal, never into the chat.

**Use it**:

| Command | What it does |
|---|---|
| `/feishu-away:away [what to do next]` | turn away mode on; Claude carries on with what you wrote (e.g. `/feishu-away:away 继续执行`) |
| `/feishu-away:away 关` | turn it off everywhere; all projects ask on the computer again |
| `/feishu-away:doctor` | check this machine, with a fix for each failed item; prompted once after install and after each upgrade |
| `/feishu-away:setup` | first-time setup, or switch apps and rebind |

**Update**: `/plugin marketplace update feishu-away`, then `/plugin update feishu-away@feishu-away` (or turn on auto-update in `/plugin`). The next session replaces the old bridge and asks you to run doctor again.

**Uninstall**: `/plugin uninstall feishu-away@feishu-away`. The background bridge notices its script is gone and exits. Settings are in `~/.feishu-away/`; delete it if you no longer need it, and disable the app on the Feishu open platform yourself.

## 🤝 Using It with devflow

With both plugins installed, their hooks run in parallel, so only one side sends each card:
- **In a devflow project** (it has `.devflow/state.json`): everything goes to devflow; use `/devflow:away`.
- **In other projects**: if devflow's away mode is on and can send, it does. If devflow is on but its bridge won't start, this plugin waits 15 seconds and sends the card itself.
- The two must use **different Feishu apps**; doctor checks this.

## 🔒 Security

- The App Secret is stored in `~/.feishu-away/config.json`, readable only by you (mode 600 on macOS). It never enters the chat or any repo.
- Only the bound person can tap a card. After binding, `status` shows who it is; if it isn't you, run `setup --rebind`.
- Passwords and tokens are masked before a card is sent. Commands and diffs are sent as their first and last lines only, and a truncated permission card says so in its title ("⚠ 内容没显示全，建议回电脑看"). This content passes through Feishu's servers.
- When you deny something on Feishu, Claude won't look for a way around it.

## 🛠 Development

```bash
python tests/test_feishu_away.py          # 98 acceptance checks with a fake Feishu, no lark-oapi needed, ~2 min
claude plugin validate .                  # marketplace manifest
claude plugin validate plugins/feishu-away
claude --plugin-dir plugins/feishu-away   # try it without installing
```

```
.claude-plugin/marketplace.json   makes the repo installable as a plugin marketplace
plugins/feishu-away/
├── hooks/        hooks.json (six events) + feishu_away_hooks.py
├── tools/        feishu_away.py (bridge, CLI, doctor) · feishu_away_remote.py (local file protocol)
│                 devflow_compat.py (yield to devflow) · usage_limit.py
├── commands/     setup · away · doctor
└── skills/feishu-away/   SKILL.md + references/ (setup guide, troubleshooting)
specs/001-feishu-away/    requirements, design, test evidence
tests/test_feishu_away.py locked acceptance tests
```

- The version lives only in `plugins/feishu-away/.claude-plugin/plugin.json`. Without a version bump, machines with auto-update on won't pick up a change.
- On a Chinese Windows console, run the tests with `PYTHONIOENCODING=utf-8`.

## 🗺 Status

Version **0.1.0**: code complete and all acceptance tests pass. Hook startup, doctor, setup and self-exit after uninstall were checked on a real Windows machine.

- [x] Permission, questions, waiting for your reply, usage-limit notices, reactions, away / back / status, per-project return
- [x] doctor, setup wizard and the request text for the admin
- [x] Coexists with devflow without duplicate cards
- [ ] Live Feishu round-trip (card layout, taps, chat, reactions, reconnects)
- [ ] Live Claude Code session test and `claude plugin eval`
- [ ] macOS live test

## 📄 License

No open-source license yet: all rights reserved. You may read and install it; ask before redistributing or reusing the code.
