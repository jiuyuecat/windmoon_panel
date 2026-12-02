# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a QQ bot plugin written in Python. It does **not** open any network connection itself: all QQ traffic goes through the host panel's system-level QQ connection. The plugin is loaded by the host application, which provides `api` and `core_api` objects.

## Architecture

* **Plugin Entry Point**: `main.py` exposes `init(api_obj, core_api_obj)` and `main(api, core_api)`. `init()` builds the client adapter, registers event listeners, registers the feature guards, the group-control feature, the management page and the web APIs; `main()` only logs (there is no background thread).
* **QQ Connection**: owned by the panel (`core/qq_connection.py` in the host, configured via the panel settings), not this plugin. Inbound group messages arrive as the `qq.group_message` event and are routed by `_on_group_message`. Outbound calls go through `_CoreQQClient` — a **thin shell over the `QQAPI` facade** (`api/qq_api.py` in the host): `await client.send_group_msg(gid, "...")`, `await client.set_group_ban(gid, uid, dur)`, `await client.delete_msg(mid)`, `await client.get_group_member_info(gid, uid)` (the last one waits for the response and returns the `data` section, or `None` on timeout/failure). OneBot action dicts are built only in the panel's `core/qq_connection.py` (`act_*` builders); this plugin builds none.
* **Message Handlers** (`features/handlers.py`): async handler functions for each bot command, plus `COMMAND_REGISTRY` (the command table that `main.py` dispatches from).
* **Utilities** (`core/utils.py`): text helpers only — `strip_cq` (strip CQ codes) and `extract_at_qq` (first `@` target from a message). There are no action builders here any more.
* **Recorder** (`core/recorder.py`): async `recorder(uid, event_type)` that appends one interaction line to `data/record.txt` via `core_api.run_blocking` (never blocks the shared event loop).
* **Configuration** (`core/configq.py`): loads `config.json` into a global `config` dict; `core_api` is injected into it by `main.init()` so feature modules can reach `run_blocking`.

## Supported Commands

Commands are triggered by group messages. The command table is `COMMAND_REGISTRY` in
`features/handlers.py`; `main.py` dispatches from it.

| Command | Notes |
|-|-|
| `.系统状态` | Server resource usage |
| `.帮助` | Help text / help image (rendered once at startup via the panel render service) |
| `.扔漂流瓶` `.捡漂流瓶` `.我的漂流瓶` `.我的瓶子` `.删除漂流瓶` | Bottle feature |
| `.语录` | Random quote from the group's quote DB (`@某人` 查别人的语录) |
| `.禁言` `.解禁` `.踢人` `.全体禁言` `.解除全体禁言` | Group admin (admin-only) |
| `.DEV.` | Debug commands: 报错 / 状态 / 清空错误 / 帮助 (admin-only) |

Messages that are **not** commands also flow through here: 违禁词检测与处罚 (withdraw +
warn + mute), 复读机 (3-repeat auto-reply), and 群语录 collection. 复读机 is one of the
three feature guards (漂流瓶 / 群管 / 复读机, `core/feature_guard.py`, toggled from the
panel's「QQBot 状态」page); the other two flows have their **own** switches on their own
pages, stored under `data/` (runtime state — never overwritten by a deploy):

- 违禁词检测（含漂流瓶内容检测档位） → 「违禁词管理」page, `data/sf_config.json`
  (`{"enabled": …, "mode": "keyword"|"full", "bottle_filter_mode": "keyword"|"full"|"off"}`)
- 群语录 + 自动采集 → 「群语录管理」page, `data/quotes_config.json` (`{"enabled": …, "collect": …}`)

Only the three guards above are listed on the status page; the detection logic reads the
config files directly (`_detect_and_record_locked`, `_load_quotes_config`, `_bottle_hit_forbidden`).

**Several features used to live here and have been extracted into their own plugins**
(`qq_like`, `qq_hitokoto`, `qq_welcome`, `qq_wordcloud`, `qq_lottery`; two more —
`qq_ban_query` / `qq_ban_feedback` — were extracted, then deleted entirely on
2026-09-24 as no longer needed). The lottery reward integration (免死金牌 /
漂流瓶奖励倍率) was removed with it. Don't look for them in this plugin. See
`文件地图.md` for the full list and for how per-group enabling works now
(the system-level 群聊控制 component, not `config.json`'s `group_features`).

## Configuration (`config.json`)

```json
{
  "main": { ... },
  "qqbot": {
    "bottle": { ... }   // 冷却 / 上限 / 字数限制等漂流瓶参数
  },
  "group_control": { ... }   // 系统层群聊控制白名单，面板写
}
```

There is no connection section and no `bottle.vip` / `bottle.bottle_filter_mode` here:
connection parameters live only in the panel, the bottle content filter mode lives in
`data/sf_config.json` (see above).

## Key Files

|File|Purpose|
|-|-|
|`main.py`|Plugin lifecycle (`init`, `main`), `_CoreQQClient` thin shell, and `_on_group_message` routing|
|`core/utils.py`|Text helpers (`strip_cq`, `extract_at_qq`)|
|`features/handlers.py`|Command implementations + `COMMAND_REGISTRY`|
|`features/quotes.py`|群语录（SQLite，`data/quotes.db`）|
|`features/penalty.py`|违禁词处罚记录与升级（`data/penalty_records.json`）|
|`features/help_image.py`|帮助图：填模板 + 调面板系统级渲染服务出图|
|`core/configq.py`|Config loader（全局 `config` / `PD` / `core_api` 注入点）|
|`core/recorder.py`|Interaction logging to `record.txt`（async，走 `run_blocking`）|
|`web/web_api.py`|All `/qqbot_api/*` endpoints|
|`config.json`|Runtime configuration (bottle tuning, group whitelist)|

## Notes for Development

* The project uses `sys.path.insert(0, ...)` at the top of every module so flat imports work when loaded as a plugin (see `文件地图.md` for the hot-reload caveat this implies).
* The bot uses CQ codes (e.g., `[CQ:at,qq={uid}]`) for at-mentions; use `extract_at_qq` / `strip_cq` instead of re-writing the regexes.
* No test suite, build system, or package manager files (e.g., `requirements.txt`, `pyproject.toml`) are present.
* To add a new command: add a handler in `handlers.py`, add an entry to `COMMAND_REGISTRY`, and (if it needs custom routing) a branch in `_on_group_message()` inside `main.py`. Reviewers of the registry-driven path need not touch `main.py`.
