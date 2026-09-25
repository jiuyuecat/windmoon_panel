# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a QQ bot plugin written in Python. It connects to a go-cqhttp (or compatible) WebSocket server to receive group messages and respond to commands. The bot is designed to be loaded as a plugin by a host application that provides `api` and `core\_api` objects with logging capabilities.

## Architecture

* **Plugin Entry Point**: `main.py` exposes `init(api\_obj, core\_api\_obj)` and `main(api, core\_api)` which the host application calls. `init()` builds the `_CoreQQClient` adapter and registers listeners; `main()` only logs (there is no background thread anymore).
* **QQ Connection**: owned by the panel, not this plugin (`core/qq_connection.py` in the host, configured by `config/qqbot.yaml`). Inbound group messages arrive as the `qq.group_message` event and are routed by `_on_group_message`. Outbound calls in `features/` still look like `await client.send(send_msg(gid, "..."))` — `_CoreQQClient` translates them to `QQConnection.call_api()` so those ~50 call sites never had to change.
* **Message Handlers** (`handlers.py`): Contains async handler functions for each bot command. Each handler receives the same `client` object (the adapter, which mimics the old `WSClient`), user ID (`uid`), and group ID (`gid`).
* **Utilities** (`utils.py`): Helper functions `send\_msg(group\_id, msg)` and `send\_like(user\_id, times)` that return go-cqhttp API action dicts.
* **Recorder** (`recorder.py`): Simple append-only logger that writes user interactions to `record.txt`.
* **Configuration** (`core/configq.py`): Loads `config.json` at runtime into a global `config` dict and extracts `Welcome\_Message`.

## Supported Commands

Commands are triggered by group messages. The command table is `COMMAND_REGISTRY` in
`features/handlers.py`; `main.py` dispatches from it.

| Command | Notes |
|-|-|
| `.系统状态` | Server resource usage |
| `.帮助` | Help text / help image |
| `.扔漂流瓶` `.捡漂流瓶` `.我的漂流瓶` `.我的瓶子` `.删除漂流瓶` | Bottle feature |
| `.语录` | Random quote from the group's quote DB |
| `.禁言` `.解禁` `.踢人` `.全体禁言` `.解除全体禁言` | Group admin (admin-only) |
| `.DEV.` | Debug commands (admin-only) |

Messages that are **not** commands also flow through here: 违禁词检测与处罚 (withdraw +
warn + mute), 复读机, and 群语录 collection. 复读机 is toggled from the panel's
「QQBot 状态」page (`core/feature_guard.py`); the other two have their **own** switches
on their own pages, stored under `data/` (runtime state — never overwritten by a deploy):

- 违禁词检测 → 「违禁词管理」page, `data/sf_config.json` (`{"enabled": …, "mode": "keyword"|"full"}`)
- 群语录 + 自动采集 → 「群语录管理」page, `data/quotes_config.json` (`{"enabled": …, "collect": …}`)

Neither is a feature guard any more, so the status page won't list them; the detection
logic reads the config directly (`_detect_and_record_locked`, `_load_quotes_config`).

**Several features used to live here and have been extracted into their own plugins**
(`qq_like`, `qq_hitokoto`, `qq_welcome`, `qq_wordcloud`, `qq_lottery`; two more —
`qq_ban_query` / `qq_ban_feedback` — were extracted, then deleted entirely on
2026-09-24 as no longer needed). Don't look for them in this plugin. See
`文件地图.md` for the full list and for how per-group enabling works now
(the system-level 群聊控制 component, not `config.json`'s `group_features`).

## Configuration (`config.json`)

```json
{
  "main": { ... },
  "qqbot": {
    "bottle": { ... }
  }
}
```

The connection section (`url` / `token` / `retry_delay` / `scope`) is **gone** as of
2026-09-16 — the plugin no longer connects to anything itself. All QQ traffic goes
through the panel's system-level connection, configured once in `config/qqbot.yaml`
(`url`, `token`, `reconnect_delay`, `heartbeat`, `scope`). Per-group enabling is the
system-level 群聊控制 whitelist (`group_control` section, editable from the panel),
not `config.json`'s `scope`.

## Key Files

|File|Purpose|
|-|-|
|`main.py`|Plugin lifecycle (`init`, `main`), `_CoreQQClient` adapter, and `_on_group_message` routing|
|`core/utils.py`|OneBot action builders (`send\_msg`, `set\_group\_ban`, `send\_like`, …)|
|`features/handlers.py`|Command implementations|
|`core/configq.py`|Config loader and global `Welcome\_Message`|
|`core/recorder.py`|Interaction logging to `record.txt`|
|`config.json`|Runtime configuration (bottle tuning, group whitelist)|

## Notes for Development

* The project uses `sys.path.insert(0, ...)` at the top of every module to ensure imports work when loaded as a plugin.
* `.一言` and the `.赞我` tail both read `data/hitokoto_all.json` (11021 entries, ~5MB) through `handlers.random_hitokoto()` / `random_hitokoto_classic()`; the library is cached in memory and reloaded only when its mtime changes. No network call is involved.
* The bot uses CQ codes (e.g., `\[CQ:at,qq={uid}]`) for at-mentions.
* No test suite, build system, or package manager files (e.g., `requirements.txt`, `pyproject.toml`) are present.
* **Optional dependency — `wordcloud`.** `features/wordcloud\_gen.py` renders the word cloud body with the `wordcloud` library when it is importable (tight packing, the layout users expect), and silently falls back to a built-in pure-Pillow rectangle/spiral layout when it is not. Install with `pip install wordcloud` (pulls in `matplotlib`; needs a C compiler only if no wheel exists for the platform). The fallback logs one warning per process, so a missing library never breaks the daily word cloud. Everything else — collection, tokenizing, stop words, frequency storage — is ours and does not involve the library.
* To add a new command: add a handler in `handlers.py`, add an entry to `COMMAND_REGISTRY`, and (if it needs custom routing) a branch in `_on_group_message()` inside `main.py`. Reviewers of the registry-driven path need not touch `main.py`.

