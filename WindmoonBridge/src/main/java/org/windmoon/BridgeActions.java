package org.windmoon;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Supplier;
import net.kyori.adventure.text.serializer.legacy.LegacyComponentSerializer;
import org.bukkit.Bukkit;
import org.bukkit.OfflinePlayer;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;

final class BridgeActions implements BridgeClient.ActionHandler {
    private final WindmoonBridge plugin;

    BridgeActions(WindmoonBridge plugin) {
        this.plugin = plugin;
    }

    @Override
    public void onAction(String execOp, Map<String, Object> frame) {
        try {
            switch (execOp) {
                case "RUN_COMMAND" -> runCommand(frame);
                case "GET_SERVER_INFO" -> serverInfo(frame);
                case "PLAYER_LIST" -> playerList(frame);
                case "PLACEHOLDER_API_QUERY" -> papiQuery(frame);
                case "SEND_TO_CHAT" -> sendToChat(frame);
                case "SEND_TO_PLAYER" -> sendToPlayer(frame);
                case "KICK_PLAYER" -> kickPlayer(frame);
                case "BIND_SUCCESS_NOTIFY" -> bindSuccess(frame);
                case "UN_BIND_NOTIFY" -> unbind(frame);
                case "CROSS_BIND_NOTIFY" -> crossBind(frame);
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

    private void runCommand(Map<String, Object> frame) {
        String command = str(frame, "command", "").trim();
        String playerName = str(frame, "player_name", "").trim();
        boolean enablePapi = bool(frame, "enable_papi", false);
        boolean asPlayer = bool(frame, "as_player", false);
        if (command.isEmpty()) {
            replyError(frame, "EMPTY", "命令是空的");
            return;
        }

        if (command.startsWith("/")) {
            command = command.substring(1);
        }
        String raw = command;
        CompletableFuture<Map<String, Object>> result = new CompletableFuture<>();
        Player online = playerName.isEmpty() ? null : Bukkit.getPlayerExact(playerName);
        if (enablePapi && online != null) {
            Schedulers.forPlayer(plugin, online, () -> {
                String resolved = resolvePapi(raw, playerName, online, true);
                Schedulers.global(plugin, () -> run(result, resolved, playerName, asPlayer));
            });
        } else {
            Schedulers.global(plugin, () -> run(result, resolvePapi(raw, playerName, online, enablePapi), playerName, asPlayer));
        }

        try {
            reply(frame, result.get(10L, TimeUnit.SECONDS));
        } catch (TimeoutException e) {
            replyError(frame, "TIMEOUT", "命令执行超时（10 秒没跑完）");
        } catch (Exception e) {
            replyError(frame, "COMMAND_FAILED", "执行失败：" + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private String resolvePapi(String command, String playerName, Player online, boolean enable) {
        if (!enable || playerName.isEmpty()) {
            return command;
        }
        if (!plugin.hasPlaceholderApi()) {
            plugin.getLogger().info("面板要求解析 PAPI 变量，但本服没装 PlaceholderAPI，命令按原样执行：" + command);
            return command;
        }
        try {
            OfflinePlayer context = online != null ? online : Bukkit.getOfflinePlayerIfCached(playerName);
            return plugin.resolvePlaceholders(context, command);
        } catch (Throwable e) {
            return command;
        }
    }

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
                result.complete(ok(note + "命令已执行（这条命令没有回显）"));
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

    private void serverInfo(Map<String, Object> frame) {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("success", true);
        data.put("name", plugin.serverName());
        data.put("version", safe(Bukkit::getVersion));
        data.put("bukkit_version", safe(Bukkit::getBukkitVersion));
        data.put("online", Bukkit.getOnlinePlayers().size());
        data.put("max", Bukkit.getMaxPlayers());
        // 面板的实时读数解析要求 tps / memory_used / max_memory 三项齐全，
        // 缺一即整份判不可用（见面板 protocol.py 的 server_info_readings）。
        // TPS 取不到时按协议明确给 null，不塞 -1 之类的哨兵值。
        double tps = StatusPayload.tps();
        data.put("tps", tps >= 0 ? tps : null);
        data.put("memory_used", StatusPayload.ramUsedMb());
        data.put("max_memory", StatusPayload.ramMaxMb());
        data.put("papi", plugin.hasPlaceholderApi());
        data.put("plugin_version", plugin.getPluginMeta().getVersion());
        reply(frame, data);
    }

    private void playerList(Map<String, Object> frame) {
        List<Object> list = new ArrayList<>();
        for (Player p : Bukkit.getOnlinePlayers()) {
            Map<String, Object> one = new LinkedHashMap<>();
            one.put("player_name", p.getName());
            one.put("player_uuid", p.getUniqueId().toString());
            list.add(one);
        }

        Map<String, Object> data = new LinkedHashMap<>();
        data.put("success", true);
        data.put("list", list);
        reply(frame, data);
    }

    private void papiQuery(Map<String, Object> frame) {
        String text = str(frame, "query_text", "");
        String playerName = str(frame, "player_name", "").trim();
        if (!plugin.hasPlaceholderApi()) {
            replyError(frame, "NO_PAPI", "本服没装 PlaceholderAPI");
            return;
        }

        Player online = playerName.isEmpty() ? null : Bukkit.getPlayerExact(playerName);
        OfflinePlayer context = online != null ? online : (playerName.isEmpty() ? null : Bukkit.getOfflinePlayerIfCached(playerName));
        CompletableFuture<String> result = new CompletableFuture<>();
        Runnable work = () -> {
            try {
                result.complete(plugin.resolvePlaceholders(context, text));
            } catch (Throwable e) {
                result.completeExceptionally(e);
            }
        };
        if (online != null) {
            Schedulers.forPlayer(plugin, online, work);
        } else {
            Schedulers.global(plugin, work);
        }

        try {
            String out = result.get(5L, TimeUnit.SECONDS);
            Map<String, Object> data = new LinkedHashMap<>();
            data.put("success", true);
            data.put("text", out);
            reply(frame, data);
        } catch (Exception e) {
            replyError(frame, "PAPI_FAILED", "变量解析失败: " + e.getMessage());
        }
    }

    private void sendToChat(Map<String, Object> frame) {
        String text = str(frame, "text", "");
        Schedulers.global(plugin, () -> Bukkit.getServer().broadcast(LegacyText.parse(text)));
        reply(frame, Map.of("success", true));
    }

    private void sendToPlayer(Map<String, Object> frame) {
        String name = str(frame, "player_name", "");
        String text = str(frame, "text", "");
        Player player = Bukkit.getPlayerExact(name);
        if (player == null) {
            replyError(frame, "NOT_ONLINE", "玩家不在线：" + name);
            return;
        }
        Schedulers.forPlayer(plugin, player, () -> player.sendMessage(LegacyText.parse(text)));
        reply(frame, Map.of("success", true));
    }

    private void kickPlayer(Map<String, Object> frame) {
        String name = str(frame, "player_name", "");
        String reason = str(frame, "reason", "被面板请出服务器");
        Player player = Bukkit.getPlayerExact(name);
        if (player == null) {
            replyError(frame, "NOT_ONLINE", "玩家不在线：" + name);
            return;
        }
        Schedulers.forPlayer(plugin, player, () -> player.kick(LegacyText.parse(reason)));
        reply(frame, Map.of("success", true));
    }

    private void bindSuccess(Map<String, Object> frame) {
        String name = str(frame, "player_name", "");
        String accountName = str(frame, "account_name", "");
        plugin.onBindSuccess(name, accountName);
        reply(frame, Map.of("success", true));
    }

    private void unbind(Map<String, Object> frame) {
        String name = str(frame, "player_name", "");
        plugin.onUnbind(name, str(frame, "kick_message", ""));
        reply(frame, Map.of("success", true));
    }

    private void crossBind(Map<String, Object> frame) {
        String name = str(frame, "player_name", "");
        String code = str(frame, "code", "");
        Player player = Bukkit.getPlayerExact(name);
        if (player == null) {
            replyError(frame, "NOT_ONLINE", "玩家不在线：" + name);
            return;
        }
        Schedulers.forPlayer(plugin, player,
                () -> player.sendMessage(LegacyText.parse("§e请在聊天栏输入 §a/easybot confirm " + code + " §e完成绑定")));
        reply(frame, Map.of("success", true));
    }

    private void reply(Map<String, Object> frame, Map<String, Object> data) {
        Object cbid = frame.get("callback_id");
        if (cbid != null && !String.valueOf(cbid).isEmpty()) {
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("op", 5);
            out.put("callback_id", String.valueOf(cbid));
            out.putAll(data);
            plugin.bridge().send(out);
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

    private static String str(Map<String, Object> frame, String key, String def) {
        Object v = frame.get(key);
        return v == null ? def : String.valueOf(v);
    }

    private static boolean bool(Map<String, Object> frame, String key, boolean def) {
        Object v = frame.get(key);
        if (v instanceof Boolean b) {
            return b;
        }
        return v == null ? def : Boolean.parseBoolean(String.valueOf(v));
    }

    private static String safe(Supplier<String> supplier) {
        try {
            String v = supplier.get();
            return v == null ? "" : v;
        } catch (Throwable e) {
            return "";
        }
    }
}
