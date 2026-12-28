package org.windmoon;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Consumer;
import java.util.function.Supplier;
import net.kyori.adventure.text.serializer.legacy.LegacyComponentSerializer;
import org.bukkit.Bukkit;
import org.bukkit.OfflinePlayer;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;

/**
 * 面板下行动作（{@code op=4}）的处理。
 *
 * <p>本类的方法都跑在桥的异步线程上（见 BridgeClient 的线程模型）。Bukkit 的查询（getPlayerExact、
 * 遍历在线玩家）和派发命令必须在全局区域线程上做，所以每个动作都是「先投到调度器，再等结果回帧」。
 */
final class BridgeActions implements BridgeClient.ActionHandler {
    /** 面板那边等回帧是 15 秒，这边最多等 10 秒，留出回帧余量 */
    private static final long COMMAND_TIMEOUT_SECONDS = 10L;
    private static final long PAPI_TIMEOUT_SECONDS = 5L;

    private final WindmoonBridge plugin;
    /** 收动作的那条连接：回帧也从它发。/wm reload 之后 plugin.bridge() 是新连接，面板认不出旧连接的 callback_id */
    private volatile BridgeClient client;

    BridgeActions(WindmoonBridge plugin) {
        this.plugin = plugin;
    }

    void attach(BridgeClient client) {
        this.client = client;
    }

    @Override
    public void onAction(String execOp, Map<String, Object> frame) {
        try {
            switch (execOp) {
                case BridgeProtocol.EXEC_RUN_COMMAND -> runCommand(frame);
                case BridgeProtocol.EXEC_GET_SERVER_INFO -> serverInfo(frame);
                case BridgeProtocol.EXEC_PLAYER_LIST -> playerList(frame);
                case BridgeProtocol.EXEC_PAPI_QUERY -> papiQuery(frame);
                case BridgeProtocol.EXEC_SEND_TO_CHAT -> sendToChat(frame);
                case BridgeProtocol.EXEC_SEND_TO_PLAYER -> sendToPlayer(frame);
                case BridgeProtocol.EXEC_KICK_PLAYER -> kickPlayer(frame);
                case BridgeProtocol.EXEC_BIND_SUCCESS_NOTIFY -> bindSuccess(frame);
                case BridgeProtocol.EXEC_UNBIND_NOTIFY -> unbind(frame);
                case BridgeProtocol.EXEC_CROSS_BIND_NOTIFY -> crossBind(frame);
                default -> {
                    plugin.getLogger().warning("面板下发了本插件不认识的动作: " + execOp);
                    replyError(frame, "UNSUPPORTED", "本插件不支持 " + execOp);
                }
            }
        } catch (Exception e) {
            plugin.getLogger().warning("执行面板动作 " + execOp + " 出错: " + e.getClass().getSimpleName() + ": " + e.getMessage());
            replyError(frame, "ERROR", e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    // ------------------------------------------------------------------
    // RUN_COMMAND / PLACEHOLDER_API_QUERY
    // ------------------------------------------------------------------

    private void runCommand(Map<String, Object> frame) {
        String command = Json.str(frame, "command", "").trim();
        String playerName = Json.str(frame, "player_name", "").trim();
        boolean enablePapi = Json.bool(frame, "enable_papi", false);
        boolean asPlayer = Json.bool(frame, "as_player", false);
        if (command.isEmpty()) {
            replyError(frame, "EMPTY", "命令是空的");
            return;
        }

        String raw = command.startsWith("/") ? command.substring(1) : command;
        CompletableFuture<Map<String, Object>> result = new CompletableFuture<>();
        // 这里是异步线程：查玩家、解析变量、派发命令都要到调度器上做
        Schedulers.global(plugin, () -> prepareCommand(result, raw, playerName, enablePapi, asPlayer));

        try {
            reply(frame, result.get(COMMAND_TIMEOUT_SECONDS, TimeUnit.SECONDS));
        } catch (TimeoutException e) {
            replyError(frame, "TIMEOUT", "命令执行超时（10 秒没跑完）");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            replyError(frame, "INTERRUPTED", "等待命令执行时被中断");
        } catch (Exception e) {
            replyError(frame, "COMMAND_FAILED", "执行失败：" + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    /**
     * 全局区域线程上跑：查玩家 → 需要时解析 PAPI 变量 → 执行命令。
     *
     * <p>变量解析跑在哪条线程看上下文：在线玩家到玩家自己的线程（Folia 下读玩家数据必须在所属区域线程）；
     * 离线玩家挪到异步线程 —— 统计这类占位符要从磁盘读玩家数据，不能占着区域线程；
     * 没给玩家名就不解析（只跑原命令，和原行为一致）。
     */
    private void prepareCommand(CompletableFuture<Map<String, Object>> result, String raw, String playerName,
                                boolean enablePapi, boolean asPlayer) {
        try {
            Player online = playerName.isEmpty() ? null : Bukkit.getPlayerExact(playerName);
            if (!enablePapi || playerName.isEmpty()) {
                run(result, raw, playerName, asPlayer);
                return;
            }
            if (online != null) {
                boolean scheduled = Schedulers.forPlayer(plugin, online, () -> {
                    String resolved = resolvePapi(raw, online);
                    Schedulers.global(plugin, () -> run(result, resolved, playerName, asPlayer));
                });
                if (scheduled) {
                    return;
                }
                // 查到人和投递之间刚好下线了：按离线玩家处理
            }
            OfflinePlayer context = Bukkit.getOfflinePlayerIfCached(playerName);
            Schedulers.async(plugin, () -> {
                String resolved = resolvePapi(raw, context);
                Schedulers.global(plugin, () -> run(result, resolved, playerName, asPlayer));
            });
        } catch (Throwable e) {
            result.completeExceptionally(e);
        }
    }

    private String resolvePapi(String command, OfflinePlayer context) {
        if (!plugin.hasPlaceholderApi()) {
            plugin.getLogger().info("面板要求解析 PAPI 变量，但本服没装 PlaceholderAPI，命令按原样执行：" + command);
            return command;
        }
        try {
            return plugin.resolvePlaceholders(context, command);
        } catch (Throwable e) {
            return command;
        }
    }

    /** 全局区域线程上执行命令并完成 result。 */
    private void run(CompletableFuture<Map<String, Object>> result, String command, String playerName, boolean asPlayer) {
        try {
            Player online = playerName.isEmpty() ? null : Bukkit.getPlayerExact(playerName);
            if (asPlayer && online != null) {
                boolean wasOp = online.isOp();
                try {
                    if (!wasOp) {
                        online.setOp(true);
                    }
                    Bukkit.dispatchCommand(online, command);
                } finally {
                    if (!wasOp) {
                        online.setOp(false);
                    }
                }
                result.complete(ok("已以 " + online.getName()
                        + " 身份执行（回显发给了该玩家，面板看不到，要看结果请去掉玩家名以控制台身份执行）"));
                return;
            }

            String note = asPlayer && online == null ? "玩家 " + playerName + " 不在线，改为控制台身份执行：\n" : "";
            List<String> messages = new ArrayList<>();
            CommandSender sender = capturingSender(messages);
            if (sender == null) {
                Bukkit.dispatchCommand(Bukkit.getConsoleSender(), command);
                result.complete(ok(note + "命令已执行（本服务端不支持捕获回显，输出请看服务器日志）"));
                return;
            }

            boolean handled = Bukkit.dispatchCommand(sender, command);
            if (!messages.isEmpty()) {
                result.complete(ok(note + String.join("\n", messages)));
            } else if (handled) {
                result.complete(ok(note + "命令已执行"));
            } else {
                result.complete(fail("UNKNOWN_COMMAND", note + "服务器里没有这条命令：" + command));
            }
        } catch (Throwable e) {
            result.completeExceptionally(e);
        }
    }

    private static CommandSender capturingSender(List<String> messages) {
        try {
            return Bukkit.createCommandSender(feedback -> messages.add(LegacyComponentSerializer.legacySection().serialize(feedback)));
        } catch (Throwable e) {
            return null;
        }
    }

    private void papiQuery(Map<String, Object> frame) {
        String text = Json.str(frame, "query_text", "");
        String playerName = Json.str(frame, "player_name", "").trim();
        if (!plugin.hasPlaceholderApi()) {
            replyError(frame, "NO_PAPI", "本服没装 PlaceholderAPI");
            return;
        }

        CompletableFuture<String> result = new CompletableFuture<>();
        Schedulers.global(plugin, () -> preparePapiQuery(result, text, playerName));

        try {
            String out = result.get(PAPI_TIMEOUT_SECONDS, TimeUnit.SECONDS);
            Map<String, Object> data = new LinkedHashMap<>();
            data.put("success", true);
            data.put("text", out);
            reply(frame, data);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            replyError(frame, "PAPI_FAILED", "变量解析失败: 等待时被中断");
        } catch (Exception e) {
            replyError(frame, "PAPI_FAILED", "变量解析失败: " + e.getMessage());
        }
    }

    /**
     * 全局区域线程上查玩家，再决定在哪解析（线程规则同 {@link #prepareCommand}）：
     * 没给玩家名 → 全局区域线程；在线 → 玩家线程；离线 → 异步线程。
     */
    private void preparePapiQuery(CompletableFuture<String> result, String text, String playerName) {
        try {
            Player online = playerName.isEmpty() ? null : Bukkit.getPlayerExact(playerName);
            if (playerName.isEmpty()) {
                complete(result, () -> plugin.resolvePlaceholders(null, text));
                return;
            }
            if (online != null && Schedulers.forPlayer(plugin, online,
                    () -> complete(result, () -> plugin.resolvePlaceholders(online, text)))) {
                return;
            }
            OfflinePlayer context = Bukkit.getOfflinePlayerIfCached(playerName);
            Schedulers.async(plugin, () -> complete(result, () -> plugin.resolvePlaceholders(context, text)));
        } catch (Throwable e) {
            result.completeExceptionally(e);
        }
    }

    private void complete(CompletableFuture<String> result, Supplier<String> work) {
        try {
            result.complete(work.get());
        } catch (Throwable e) {
            result.completeExceptionally(e);
        }
    }

    // ------------------------------------------------------------------
    // 服务器信息 / 玩家列表
    // ------------------------------------------------------------------

    private void serverInfo(Map<String, Object> frame) {
        // 人数、版本这些要在全局区域线程上读；整份回帧在那里拼完直接发
        onGlobal(frame, () -> reply(frame, StatusPayload.serverInfo(plugin)));
    }

    private void playerList(Map<String, Object> frame) {
        // 遍历在线玩家必须在全局区域线程上做，而且要先拷一份快照（进退服并发时会 CME）
        onGlobal(frame, () -> {
            List<Object> list = new ArrayList<>();
            for (Player p : StatusPayload.onlinePlayers()) {
                Map<String, Object> one = new LinkedHashMap<>();
                one.put("player_name", p.getName());
                one.put("player_uuid", p.getUniqueId().toString());
                list.add(one);
            }

            Map<String, Object> data = new LinkedHashMap<>();
            data.put("success", true);
            data.put("list", list);
            reply(frame, data);
        });
    }

    /** 在全局区域线程上跑一段带回帧的活；出异常就按 ERROR 回帧，别让面板那边干等到超时 */
    private void onGlobal(Map<String, Object> frame, Runnable body) {
        Schedulers.global(plugin, () -> {
            try {
                body.run();
            } catch (Exception e) {
                plugin.getLogger().warning("处理面板动作 " + Json.str(frame, "exec_op", "") + " 出错: "
                        + e.getClass().getSimpleName() + ": " + e.getMessage());
                replyError(frame, "ERROR", e.getClass().getSimpleName() + ": " + e.getMessage());
            }
        });
    }

    // ------------------------------------------------------------------
    // 消息 / 踢人 / 绑定通知
    // ------------------------------------------------------------------

    private void sendToChat(Map<String, Object> frame) {
        String text = Json.str(frame, "text", "");
        Schedulers.global(plugin, () -> Bukkit.getServer().broadcast(LegacyText.parse(text)));
        reply(frame, Map.of("success", true));
    }

    private void sendToPlayer(Map<String, Object> frame) {
        String text = Json.str(frame, "text", "");
        withPlayer(frame, Json.str(frame, "player_name", ""), player -> player.sendMessage(LegacyText.parse(text)));
    }

    private void kickPlayer(Map<String, Object> frame) {
        String reason = Json.str(frame, "reason", "被面板请出服务器");
        withPlayer(frame, Json.str(frame, "player_name", ""), player -> player.kick(LegacyText.parse(reason)));
    }

    /**
     * 对某个在线玩家做一件事：全局区域线程查人 → 投到玩家自己的线程执行。
     * 回帧在调度结果出来之后才发：查不到人、或玩家已退服导致 EntityScheduler 拒收，都回 NOT_ONLINE，不回假的 success。
     */
    private void withPlayer(Map<String, Object> frame, String name, Consumer<Player> action) {
        onGlobal(frame, () -> {
            Player player = name.isEmpty() ? null : Bukkit.getPlayerExact(name);
            boolean delivered = player != null && Schedulers.forPlayer(plugin, player, () -> action.accept(player));
            if (delivered) {
                reply(frame, Map.of("success", true));
            } else {
                replyError(frame, "NOT_ONLINE", "玩家不在线：" + name);
            }
        });
    }

    private void bindSuccess(Map<String, Object> frame) {
        plugin.onBindSuccess(Json.str(frame, "player_name", ""), Json.str(frame, "account_name", ""));
        reply(frame, Map.of("success", true));
    }

    private void unbind(Map<String, Object> frame) {
        plugin.onUnbind(Json.str(frame, "player_name", ""), Json.str(frame, "kick_message", ""));
        reply(frame, Map.of("success", true));
    }

    private void crossBind(Map<String, Object> frame) {
        String code = Json.str(frame, "code", "");
        withPlayer(frame, Json.str(frame, "player_name", ""),
                player -> player.sendMessage(LegacyText.parse("§e请在聊天栏输入 §a/wm bind " + code + " §e完成绑定")));
    }

    // ------------------------------------------------------------------
    // 回帧
    // ------------------------------------------------------------------

    private void reply(Map<String, Object> frame, Map<String, Object> data) {
        Object cbid = frame.get("callback_id");
        if (cbid == null || String.valueOf(cbid).isEmpty()) {
            return;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("op", BridgeProtocol.OP_CALLBACK);
        out.put("callback_id", String.valueOf(cbid));
        out.putAll(data);
        BridgeClient target = client != null ? client : plugin.bridge();
        if (target != null) {
            target.send(out);
        }
    }

    private void replyError(Map<String, Object> frame, String code, String message) {
        reply(frame, fail(code, message));
    }

    private static Map<String, Object> ok(String result) {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("success", true);
        data.put("result", result == null ? "" : result);
        return data;
    }

    private static Map<String, Object> fail(String code, String message) {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("success", false);
        data.put("error", code);
        data.put("message", message == null ? "" : message);
        return data;
    }
}
