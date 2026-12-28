"""
退群事件
========

有人退群（或把机器人踢了）时做什么 —— EasyBot 的 `dp/quit_options.json`：

    {"options": {"qq.808846076": {"send_quit_message": false,
                                  "message": null,
                                  "social_account_unbind_on_exit": true}}}

两条动作互相独立：
  - `send_quit_message`：往群里发一条告别消息，占位符 `#member_id`（QQ 号）、
    `#names`（他名下的游戏名，可能多个）、`#group_name`（群名）
  - `social_account_unbind_on_exit`：把他名下的玩家**全部解绑**

「解绑」是重的一步：玩家可能是误退群、或者换了号。所以它是**每个群单独开关**的，
迁移时原样搬过来，不会因为某个群开了就影响别的群。

## 一个容易踩的坑

OneBot 的 `group_decrease` 有三种 sub_type：leave（自己退）、kick（被管理员踢）、
kick_me（**机器人被踢**）。第三种时 uid 是机器人自己，把他当普通成员处理会误发消息、
甚至误解绑 —— 所以这里明确跳过。
"""

from . import ctx, db
from . import binding, nickname, settings

#: OneBot 的 sub_type：机器自己被踢/退群。这种不该走「成员退群」的逻辑。
_SELF_SUBTYPES = ("kick_me", "leave_me")


async def on_group_decrease(ev) -> None:
    gid = str(ev.gid or "")
    uid = str(ev.uid or "")
    sub_type = str(ev.data.get("sub_type") or "")
    nickname.clear_cache()      # 群成员变了，名片判定的缓存立刻作废
    if sub_type in _SELF_SUBTYPES:
        # 机器人自己被踢出群：只记日志，顺手把这个群标成停用（否则面板还会往
        # 一个发不进去的群发消息，页面上却显示「启用中」）。
        await ctx.ablocking(db.update_group, gid, enabled=0)
        ctx.warn(f"[退群] 机器人被移出群 {gid}（sub_type={sub_type}），该群已自动停用")
        return
    if not uid:
        return

    opt = await ctx.ablocking(settings.quit_of, gid)
    if not opt.get("send_quit_message") and not opt.get("social_account_unbind_on_exit"):
        return

    social = await ctx.ablocking(db.find_social_account, "qq", uid)
    players = await ctx.ablocking(db.find_players_of_social, "qq", uid) if social else []
    names = "、".join(str(p.get("name") or "") for p in players or [])

    if opt.get("send_quit_message"):
        group = await ctx.ablocking(db.get_group, gid)
        # 模板由管理员配置（可能含 #at / CQ 段），只转义填进去的玩家名与群名。
        group_name = str((group or {}).get("name") or gid)
        text = binding.render_message(
            str(opt.get("message") or ""), user=ctx.cq_escape(names), social=uid,
            server=ctx.cq_escape(group_name))
        text = (text.replace("#member_id", uid)
                    .replace("#names", ctx.cq_escape(names or "（没有绑定游戏账号）"))
                    .replace("#group_name", ctx.cq_escape(group_name)))
        if text.strip():
            await ctx.asend_group(gid, text)

    if opt.get("social_account_unbind_on_exit") and social:
        count = await ctx.ablocking(db.unbind_social, int(social["id"]))
        if count:
            ctx.info(f"[退群] {uid} 退群，已解绑其名下 {count} 个玩家")
            for p in players or []:
                await binding.notify_unbind(str(p.get("name") or ""),
                                            str(social.get("uuid") or ""))
            await ctx.aemit("mc.unbound", player=(players or [{}])[0], social=social,
                            group_id=gid, uid=uid, reason="quit_group")


async def on_group_increase(ev) -> None:
    """有人进群：把 EasyBot 的入群欢迎语发出去。

    欢迎语存在群表的 `welcome` 字段里（迁移时从 `group_options_all.json` 搬过来）。
    支持 EasyBot 的两个特殊标记：
        `#at`               @一下刚进群的人
        `#image(路径或URL)`  发一张图
    """
    gid = str(ev.gid or "")
    uid = str(ev.uid or "")
    group = await ctx.ablocking(db.get_group, gid)
    nickname.clear_cache()      # 群里多了一个人，名片判定缓存作废
    if not (group or {}).get("welcome_enabled", True):
        return                              # 弹窗里的「启用欢迎语」关着，文字留着不发
    welcome = str((group or {}).get("welcome") or "").strip()
    if not welcome:
        return

    # 欢迎语由管理员在「群组管理」里配置，#at / #image(...) 展开出的 CQ 段是
    # 有意为之，不能对整段做 CQ 转义；uid 是 OneBot 给的纯数字 QQ 号。
    text = welcome.replace("#at", f"[CQ:at,qq={uid}]")
    if "#image(" in text:
        text = _expand_images(text)
    await ctx.asend_group(gid, text)


def _expand_images(text: str) -> str:
    """把 `#image(x)` 换成 CQ 图片码。http(s) 走 URL，其余当作本地文件路径。

    OneBot 的 file:// 支持得看后端实现，所以本地路径原样传 —— 后端（NapCat /
    Lagrange）都认绝对路径。面板不替它做 base64（大图会把消息撑爆）。
    """
    import re as _re

    def _sub(m):
        target = m.group(1).strip()
        if target.startswith(("http://", "https://")):
            return f"[CQ:image,file={target}]"
        # 本地路径：统一成正斜杠的 file:/// 绝对路径（Windows 的反斜杠
        # OneBot 不认；Linux 的绝对路径去掉开头斜杠正好凑足三根）。
        path = target.replace("\\", "/").lstrip("/")
        return f"[CQ:image,file=file:///{path}]"

    return _re.sub(r"#image\(([^)]*)\)", _sub, text)
