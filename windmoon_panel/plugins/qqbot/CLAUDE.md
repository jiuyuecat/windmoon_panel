# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a QQ bot plugin written in Python. It connects to a go-cqhttp (or compatible) WebSocket server to receive group messages and respond to commands. The bot is designed to be loaded as a plugin by a host application that provides `api` and `core\_api` objects with logging capabilities.

## Architecture

* **Plugin Entry Point**: `main.py` exposes `init(api\_obj, core\_api\_obj)` and `main(api, core\_api)` which the host application calls. It spawns a daemon thread that runs an asyncio event loop for the WebSocket client.
* **WebSocket Client** (`ws\_client.py`): A reusable WebSocket client built on `websockets` with auto-reconnect, optional Bearer token auth, and async callback hooks (`on\_open`, `on\_message`, `on\_close`, `on\_error`).
* **Message Handlers** (`handlers.py`): Contains async handler functions for each bot command. Each handler receives the `WSClient` instance, user ID (`uid`), and group ID (`gid`).
* **Utilities** (`utils.py`): Helper functions `send\_msg(group\_id, msg)` and `send\_like(user\_id, times)` that return go-cqhttp API action dicts.
* **Recorder** (`recorder.py`): Simple append-only logger that writes user interactions to `record.txt`.
* **Configuration** (`core/configq.py`): Loads `config.json` at runtime into a global `config` dict and extracts `Welcome\_Message`.

## Supported Commands

Commands are triggered by group messages (case-insensitive after `.`):

* `.赞我` — Sends 10 likes to the user and appends a random quote from the local library `data/hitokoto_all.json`.
* `.一言` — Replies with a random quote from the same local library, formatted `text\n——author《source》`, without at-mentioning the caller.
* `.随机数` — Replies with a random number between 1 and 100.
* `.帮助` — Lists available commands.

## Configuration (`config.json`)

```json
{
  "main": { ... },
  "qqbot": {
    "url": "ws://localhost:8080",
    "token": "",
    "retry\_delay": 5000,
    "scope": \[619473451, 967257195]
  }
}
```

* `url`: WebSocket endpoint of the go-cqhttp server.
* `token`: Optional Bearer token for authentication.
* `retry\_delay`: Reconnection delay in milliseconds (passed to `WSClient` as seconds).
* `scope`: List of group IDs the bot listens to. If empty, it listens to all groups.

## Key Files

|File|Purpose|
|-|-|
|`main.py`|Plugin lifecycle (`init`, `main`) and message routing|
|`ws\_client.py`|Reusable WebSocket client with reconnect logic|
|`handlers.py`|Command implementations|
|`utils.py`|go-cqhttp action builders (`send\_msg`, `send\_like`)|
|`core/configq.py`|Config loader and global `Welcome\_Message`|
|`recorder.py`|Interaction logging to `record.txt`|
|`config.json`|Runtime configuration|

## Notes for Development

* The project uses `sys.path.insert(0, ...)` at the top of every module to ensure imports work when loaded as a plugin.
* `.一言` and the `.赞我` tail both read `data/hitokoto_all.json` (11021 entries, ~5MB) through `handlers.random_hitokoto()` / `random_hitokoto_classic()`; the library is cached in memory and reloaded only when its mtime changes. No network call is involved.
* The bot uses CQ codes (e.g., `\[CQ:at,qq={uid}]`) for at-mentions.
* No test suite, build system, or package manager files (e.g., `requirements.txt`, `pyproject.toml`) are present.
* **Optional dependency — `wordcloud`.** `features/wordcloud\_gen.py` renders the word cloud body with the `wordcloud` library when it is importable (tight packing, the layout users expect), and silently falls back to a built-in pure-Pillow rectangle/spiral layout when it is not. Install with `pip install wordcloud` (pulls in `matplotlib`; needs a C compiler only if no wheel exists for the platform). The fallback logs one warning per process, so a missing library never breaks the daily word cloud. Everything else — collection, tokenizing, stop words, frequency storage — is ours and does not involve the library.
* To add a new command: add a handler in `handlers.py`, import it in `main.py`, and add a routing branch in `ws\_main()` inside `main.py`.

