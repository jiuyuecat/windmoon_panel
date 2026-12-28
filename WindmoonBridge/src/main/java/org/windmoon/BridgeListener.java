package org.windmoon;

import io.papermc.paper.event.player.AsyncChatEvent;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.serializer.plain.PlainTextComponentSerializer;
import org.bukkit.World;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.PlayerDeathEvent;
import org.bukkit.event.player.AsyncPlayerPreLoginEvent;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.event.player.AsyncPlayerPreLoginEvent.Result;

final class BridgeListener implements Listener {
    private final WindmoonBridge plugin;

    BridgeListener(WindmoonBridge plugin) {
        this.plugin = plugin;
    }

    /**
     * 进服拦截。这里会调 {@code event.disallow(...)} 改登录结果，所以不能用 MONITOR ——
     * Bukkit 的约定是 MONITOR 只能观察、不能改动事件结果，改结果的监听器用 HIGHEST。
     */
    @EventHandler(priority = EventPriority.HIGHEST)
    public void onPreLogin(AsyncPlayerPreLoginEvent event) {
        if (event.getLoginResult() == Result.ALLOWED) {
            Map<String, Object> info = new LinkedHashMap<>();
            info.put("player_name", event.getName());
            info.put("player_uuid", event.getUniqueId().toString());
            info.put("ip", address(event));
            Map<String, Object> frame = this.packet(BridgeProtocol.EXEC_PLAYER_JOIN, true);
            frame.put("player", info);
            plugin.bridgeHandlePreLogin(frame, event);
        }
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void onJoin(PlayerJoinEvent event) {
        Player player = event.getPlayer();
        Map<String, Object> info = this.sessionInfo(player);
        String name = player.getName();
        boolean ungated = plugin.consumeUngated(player.getUniqueId());
        plugin.activity().begin(player.getUniqueId());
        Schedulers.async(plugin, () -> {
            BridgeClient client = plugin.bridge();
            if (client != null) {
                Map<String, Object> enter = this.packet(BridgeProtocol.EXEC_SYNC_ENTER_EXIT_MESSAGE, false);
                enter.put("player", info);
                enter.put("is_enter", true);
                enter.put("time", nowSeconds());
                client.send(enter);

                Map<String, Object> rec = this.packet(BridgeProtocol.EXEC_DATA_RECORD, false);
                rec.put("name", name);
                rec.put("data", "进入服务器");
                rec.put("type", BridgeProtocol.RECORD_JOIN);
                rec.put("token", plugin.bridgeKey());
                client.send(rec);

                if (ungated) {
                    Map<String, Object> frame = this.packet(BridgeProtocol.EXEC_PLAYER_JOIN, true);
                    frame.put("player", info);
                    plugin.bridgeHandleJoin(frame, name);
                }
            }
        });
    }

    @EventHandler(priority = EventPriority.MONITOR)
    public void onQuit(PlayerQuitEvent event) {
        Player player = event.getPlayer();
        Map<String, Object> info = this.sessionInfo(player);
        // 玩家对象只在本事件线程（主线程 / 区域线程）上调度的任务里有效：名字、UUID 都先取好，异步任务只拿值
        String name = player.getName();
        UUID uuid = player.getUniqueId();
        plugin.activity().sampleNow(player);
        Schedulers.async(plugin, () -> {
            BridgeClient client = plugin.bridge();
            if (client != null) {
                Map<String, Object> frame = this.packet(BridgeProtocol.EXEC_SYNC_ENTER_EXIT_MESSAGE, false);
                frame.put("player", info);
                frame.put("is_enter", false);
                frame.put("time", nowSeconds());
                frame.putAll(plugin.activity().finish(uuid));
                client.send(frame);

                Map<String, Object> rec = this.packet(BridgeProtocol.EXEC_DATA_RECORD, false);
                rec.put("name", name);
                rec.put("data", "退出服务器");
                rec.put("type", BridgeProtocol.RECORD_OTHER);
                rec.put("token", plugin.bridgeKey());
                client.send(rec);
            }
        });
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onDeath(PlayerDeathEvent event) {
        Player player = event.getEntity();
        String raw = plain(event.deathMessage());
        String killer = player.getKiller() != null ? player.getKiller().getName() : "";
        String name = player.getName();
        Map<String, Object> info = this.playerInfo(player, true);
        Schedulers.async(plugin, () -> {
            Map<String, Object> frame = this.packet(BridgeProtocol.EXEC_SYNC_DEATH_MESSAGE, false);
            frame.put("player", info);
            frame.put("raw", raw);
            frame.put("killer", killer);
            send(frame);

            Map<String, Object> rec = this.packet(BridgeProtocol.EXEC_DATA_RECORD, false);
            rec.put("name", name);
            rec.put("data", raw);
            rec.put("type", BridgeProtocol.RECORD_DEATH);
            rec.put("token", plugin.bridgeKey());
            send(rec);
        });
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onChat(AsyncChatEvent event) {
        Player player = event.getPlayer();
        String message = plain(event.message());
        if (!message.isBlank()) {
            Map<String, Object> info = this.playerInfo(player, true);
            Schedulers.async(plugin, () -> {
                Map<String, Object> frame = this.packet(BridgeProtocol.EXEC_SYNC_MESSAGE, false);
                frame.put("player", info);
                frame.put("message", message);
                frame.put("use_command", false);
                send(frame);
            });
        }
    }

    /**
     * 发一帧上行通知。桥没配置（bridge.enabled=false 或 url / key 为空）时 {@code plugin.bridge()} 是 null，
     * 这里统一判空 —— 聊天、死亡这些事件在没有面板的服务器上也照样会触发，不能让它们抛 NPE。
     */
    private void send(Map<String, Object> frame) {
        BridgeClient client = plugin.bridge();
        if (client != null) {
            client.send(frame);
        }
    }

    private Map<String, Object> packet(String execOp, boolean withCallback) {
        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("op", BridgeProtocol.OP_PACKET);
        frame.put("exec_op", execOp);
        if (!withCallback) {
            frame.put("callback_id", "");
        }
        return frame;
    }

    private Map<String, Object> playerInfo(Player player, boolean withRaw) {
        Map<String, Object> info = new LinkedHashMap<>();
        info.put("player_name", player.getName());
        info.put("player_uuid", player.getUniqueId().toString());
        info.put("ip", safeIp(player));
        if (withRaw) {
            info.put("player_name_raw", player.getName());
        }
        return info;
    }

    private Map<String, Object> sessionInfo(Player player) {
        Map<String, Object> info = this.playerInfo(player, false);
        info.put("join_address", joinAddress(player));
        info.put("first_played", firstPlayed(player));
        info.put("world", worldName(player));
        int ping = pingOf(player);
        if (ping >= 0) {
            info.put("ping", ping);
        }
        return info;
    }

    private static String worldName(Player player) {
        try {
            World world = player.getWorld();
            if (world == null) {
                return "";
            }
            String name = world.getName();
            return name == null ? "" : name;
        } catch (Throwable e) {
            return "";
        }
    }

    private static String joinAddress(Player player) {
        try {
            InetSocketAddress host = player.getVirtualHost();
            if (host == null) {
                return "";
            }
            String name = host.getHostString();
            return name == null ? "" : name;
        } catch (Throwable e) {
            return "";
        }
    }

    private static long firstPlayed(Player player) {
        try {
            long ms = player.getFirstPlayed();
            return ms > 0L ? ms / 1000L : 0L;
        } catch (Throwable e) {
            return 0L;
        }
    }

    private static int pingOf(Player player) {
        try {
            return player.getPing();
        } catch (Throwable e) {
            return -1;
        }
    }

    private static long nowSeconds() {
        return System.currentTimeMillis() / 1000L;
    }

    private static String safeIp(Player player) {
        try {
            if (player.getAddress() != null && player.getAddress().getAddress() != null) {
                return player.getAddress().getAddress().getHostAddress();
            }
        } catch (Throwable ignored) {
        }
        return "";
    }

    private static String address(AsyncPlayerPreLoginEvent event) {
        try {
            InetAddress addr = event.getAddress();
            return addr == null ? "" : addr.getHostAddress();
        } catch (Throwable e) {
            return "";
        }
    }

    private static String plain(Component component) {
        if (component == null) {
            return "";
        }
        try {
            return PlainTextComponentSerializer.plainText().serialize(component);
        } catch (Throwable e) {
            return "";
        }
    }
}
