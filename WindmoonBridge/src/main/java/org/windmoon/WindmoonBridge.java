package org.windmoon;

import io.papermc.paper.threadedregions.scheduler.ScheduledTask;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;
import org.bukkit.Bukkit;
import org.bukkit.OfflinePlayer;
import org.bukkit.command.PluginCommand;
import org.bukkit.entity.Player;
import org.bukkit.event.player.AsyncPlayerPreLoginEvent;
import org.bukkit.event.player.AsyncPlayerPreLoginEvent.Result;
import org.bukkit.plugin.java.JavaPlugin;

public final class WindmoonBridge extends JavaPlugin {
    private volatile ScheduledTask reportTask;
    private volatile ScheduledTask pluginListTask;
    private volatile BridgeClient bridge;
    private final PlayerActivity activity = new PlayerActivity(this);
    private volatile boolean papiAvailable = false;
    private final Map<UUID, Long> ungated = new ConcurrentHashMap<>();

    @Override
    public void onEnable() {
        saveDefaultConfig();
        ConfigUpdater.apply(this);

        PluginCommand wm = getCommand("wm");
        if (wm != null) {
            wm.setExecutor(new FeedbackCommand(this));
            wm.setTabCompleter(new FeedbackTabCompleter(this));
        } else {
            getLogger().severe("找不到 /wm 指令，请检查 plugin.yml 是否完整");
        }

        papiAvailable = Bukkit.getPluginManager().getPlugin("PlaceholderAPI") != null;
        if (papiAvailable) {
            getLogger().info("检测到 PlaceholderAPI，变量查询可用");
            registerEzStatisticExpansion();
        }

        getServer().getPluginManager().registerEvents(new BridgeListener(this), this);
        startReporter();
        startPluginListReporter();
        startBridge();
        getLogger().info("WindmoonBridge " + pluginVersion() + " 已启动，面板 MC 桥: "
                + (bridgeUrl().isBlank() ? "(未配置)" : bridgeUrl()));
    }

    @Override
    public void onDisable() {
        stopReporter();
        stopPluginListReporter();
        activity.stop();
        stopBridge();
        getLogger().info("WindmoonBridge 已关闭");
    }

    private String pluginVersion() {
        try {
            String v = getPluginMeta().getVersion();
            return v != null && !v.isBlank() ? v : "?";
        } catch (Throwable e) {
            return "?";
        }
    }

    /**
     * 独立注册 ez-statistic 统计占位符，让不装 EasyBot 的服务器也能解析
     * {@code %ez-statistic_PLAY_ONE_MINUTE%} 这类变量。
     *
     * <p>冲突保护：注册前先看 PAPI 是否已有 identifier 为 {@code ez-statistic} 的扩展
     * （例如服务器真装了 EasyBot），有就跳过并记 INFO，绝不覆盖。整个过程 try/catch 包住，
     * 任何失败都只打日志，不影响桥插件核心功能。
     */
    private void registerEzStatisticExpansion() {
        try {
            if (me.clip.placeholderapi.PlaceholderAPI.isRegistered("ez-statistic")) {
                getLogger().info("检测到已注册的 ez-statistic 占位符扩展（例如 EasyBot），跳过注册以避免冲突");
                return;
            }
            EzStatisticExpansion expansion = new EzStatisticExpansion(this);
            if (expansion.register()) {
                getLogger().info("已独立注册 ez-statistic 统计占位符扩展（无需 EasyBot）");
            } else {
                getLogger().warning("ez-statistic 统计占位符扩展注册失败，跳过（不影响桥插件核心功能）");
            }
        } catch (Throwable t) {
            getLogger().warning("注册 ez-statistic 统计占位符扩展时出错: "
                    + t.getClass().getSimpleName() + ": " + t.getMessage());
        }
    }

    PlayerActivity activity() {
        return activity;
    }

    private void startBridge() {
        if (!getConfig().getBoolean("bridge.enabled", true)) {
            getLogger().info("双向桥已在 config.yml 里关闭，插件不连面板（既不上报也不收命令）");
        } else if (!bridgeUrl().isBlank() && !bridgeKey().isBlank()) {
            BridgeClient client = new BridgeClient(this, new BridgeActions(this));
            bridge = client;
            Schedulers.async(this, client::connect);
        } else {
            getLogger().warning("面板 MC 桥地址或服务器密钥还没填，跳过连接 —— 请到面板「MC 服务器」页添加服务器，把给出的地址和密钥填进 config.yml 的 bridge.url / bridge.key");
        }
    }

    private void stopBridge() {
        BridgeClient client = bridge;
        if (client != null) {
            client.disconnect();
        }
    }

    public void restartBridge() {
        stopBridge();
        startBridge();
    }

    BridgeClient bridge() {
        return bridge;
    }

    public boolean hasPlaceholderApi() {
        return papiAvailable;
    }

    void onBridgeReady() {
        Schedulers.async(this, () -> {
            sendServerState();
            sendPluginList();
        });
    }

    void bridgeHandlePreLogin(Map<String, Object> frame, AsyncPlayerPreLoginEvent event) {
        String playerName = event.getName();
        BridgeClient client = bridge;
        BridgeClient.Reply reply = client != null && client.isReady()
                ? client.call(frame, Math.max(3, timeoutSeconds())) : null;
        if (reply != null && reply.ok) {
            if (reply.bool("kick", false)) {
                String message = reply.str("kick_message", "");
                if (message.isEmpty()) {
                    message = "请先按提示完成绑定后再进入服务器";
                }
                event.disallow(Result.KICK_OTHER, LegacyText.parse(message));
            }
        } else {
            String why = reply == null ? "面板没连上" : "面板没回复（" + reply.str("message", "未知原因") + "）";
            if (getConfig().getBoolean("bind.fail_closed", false)) {
                getLogger().warning("登录校验拿不到面板判定（" + playerName + "：" + why + "），bind.fail_closed=true → 拦下");
                event.disallow(Result.KICK_OTHER, LegacyText.parse("§c服务器暂时无法校验账号，请稍后再试"));
            } else {
                getLogger().warning("登录校验拿不到面板判定（" + playerName + "：" + why + "），放行；他进服时会再补问一次");
                ungated.put(event.getUniqueId(), System.currentTimeMillis());
                pruneUngated();
            }
        }
    }

    boolean consumeUngated(UUID uuid) {
        return ungated.remove(uuid) != null;
    }

    private void pruneUngated() {
        long cutoff = System.currentTimeMillis() - TimeUnit.MINUTES.toMillis(10L);
        ungated.entrySet().removeIf(entry -> entry.getValue() < cutoff);
    }

    void bridgeHandleJoin(Map<String, Object> frame, String playerName) {
        Schedulers.async(this, () -> {
            BridgeClient client = bridge;
            if (client != null && client.isReady()) {
                BridgeClient.Reply reply = client.call(frame, Math.max(3, timeoutSeconds()));
                if (!reply.ok) {
                    getLogger().warning("进服校验没拿到面板回复（" + playerName + "）：" + reply.str("message", "未知原因"));
                } else if (reply.bool("kick", false)) {
                    String message = reply.str("kick_message", "");
                    if (message.isEmpty()) {
                        message = "请先按提示完成绑定后再进入服务器";
                    }
                    String reason = message;
                    Player player = Bukkit.getPlayerExact(playerName);
                    if (player != null) {
                        Schedulers.forPlayer(this, player, () -> player.kick(LegacyText.parse(reason)));
                    }
                }
            }
        });
    }

    void onBindSuccess(String playerName, String accountName) {
        Schedulers.global(this, () -> {
            Player player = Bukkit.getPlayerExact(playerName);
            if (player != null) {
                player.sendMessage(LegacyText.parse("§a绑定成功！已关联到 " + accountName));
            }
            getServer().broadcast(LegacyText.parse("§e" + playerName + " §a已完成绑定"));
        });
    }

    void onUnbind(String playerName, String kickMessage) {
        Schedulers.global(this, () -> {
            if (kickMessage != null && !kickMessage.isBlank()) {
                Player player = Bukkit.getPlayerExact(playerName);
                if (player != null) {
                    Schedulers.forPlayer(this, player, () -> player.kick(LegacyText.parse(kickMessage)));
                }
            }
        });
    }

    public void startReporter() {
        stopReporter();
        if (!getConfig().getBoolean("report.enabled", true)) {
            getLogger().info("状态上报已在 config.yml 里关闭");
        } else if (!bridgeUrl().isBlank() && !bridgeKey().isBlank()) {
            activity.start();
            long interval = Math.max(10L, getConfig().getLong("report.interval_seconds", 30L));
            reportTask = Schedulers.asyncTimer(this, this::reportStatus, 5L, interval);
            getLogger().info("状态上报已启动，每 " + interval + " 秒一次");
        } else {
            getLogger().warning("面板 MC 桥地址或服务器密钥还没填，跳过状态上报 —— 请到面板「MC 服务器」页添加服务器，把给出的地址和密钥填进 config.yml 的 bridge.url / bridge.key");
        }
    }

    public void stopReporter() {
        Schedulers.cancel(reportTask);
        reportTask = null;
        activity.stop();
    }

    private void reportStatus() {
        try {
            BridgeClient client = bridge;
            if (client == null || !client.isReady()) {
                return;
            }
            sendServerState();
        } catch (Exception e) {
            getLogger().warning("状态上报出错: " + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private void sendServerState() {
        BridgeClient client = bridge;
        if (client != null && client.isReady()) {
            Map<String, Object> frame = new LinkedHashMap<>();
            frame.put("op", 4);
            frame.put("exec_op", "SERVER_STATE_CHANGED");
            frame.put("callback_id", "");
            frame.put("token", bridgeKey());
            frame.put("players", String.join(",", playerNames()));
            frame.put("online", Bukkit.getOnlinePlayers().size());
            frame.put("max", Bukkit.getMaxPlayers());
            putIfPositive(frame, "tps", StatusPayload.tps());
            frame.put("motd", StatusPayload.motd());
            frame.put("core", safe(Bukkit::getName));
            frame.put("version", safe(Bukkit::getVersion));
            double[] mspt = StatusPayload.mspt();
            putIfPositive(frame, "mspt_avg", mspt[0]);
            putIfPositive(frame, "mspt_95", mspt[1]);
            putIfPositive(frame, "mspt_jitter", mspt[2]);
            putIfPositive(frame, "cpu", StatusPayload.cpu());
            putIfPositive(frame, "cpu_temp", StatusPayload.cpuTemp());
            long ramUsed = StatusPayload.ramUsedMb();
            long ramMax = StatusPayload.ramMaxMb();
            if (ramUsed >= 0L) {
                frame.put("ram_used", ramUsed);
            }
            if (ramMax > 0L) {
                frame.put("ram_max", ramMax);
            }
            long diskFree = StatusPayload.diskFreeMb();
            if (diskFree >= 0L) {
                frame.put("disk_free", diskFree);
            }
            long uptime = StatusPayload.uptimeSeconds();
            if (uptime >= 0L) {
                frame.put("uptime", uptime);
            }
            int[] ping = StatusPayload.ping();
            if (ping != null) {
                frame.put("ping_min", ping[0]);
                frame.put("ping_avg", ping[1]);
                frame.put("ping_max", ping[2]);
            }
            frame.put("profile", StatusPayload.profile(this));
            client.send(frame);
        }
    }

    private static void putIfPositive(Map<String, Object> frame, String key, double value) {
        if (value >= 0.0) {
            frame.put(key, value);
        }
    }

    public void startPluginListReporter() {
        stopPluginListReporter();
        if (getConfig().getBoolean("report.plugin_list", true)) {
            if (!bridgeUrl().isBlank() && !bridgeKey().isBlank()) {
                long interval = Math.max(60L, getConfig().getLong("report.plugin_list_seconds", 1800L));
                pluginListTask = Schedulers.asyncTimer(this, this::reportPluginList, 10L, interval);
            }
        }
    }

    public void stopPluginListReporter() {
        Schedulers.cancel(pluginListTask);
        pluginListTask = null;
    }

    private void reportPluginList() {
        try {
            BridgeClient client = bridge;
            if (client == null || !client.isReady()) {
                return;
            }
            sendPluginList();
        } catch (Exception e) {
            getLogger().warning("插件清单上报出错: " + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private void sendPluginList() {
        BridgeClient client = bridge;
        if (client != null && client.isReady()) {
            Map<String, Object> frame = new LinkedHashMap<>();
            frame.put("op", 4);
            frame.put("exec_op", "PLUGIN_LIST");
            frame.put("callback_id", "");
            frame.put("token", bridgeKey());
            frame.put("plugins", StatusPayload.pluginList());
            frame.put("online", Bukkit.getOnlinePlayers().size());
            client.send(frame);
        }
    }

    private List<String> playerNames() {
        List<String> names = new ArrayList<>();
        for (Player p : Bukkit.getOnlinePlayers()) {
            names.add(p.getName());
        }
        return names;
    }

    public String bridgeUrl() {
        return getConfig().getString("bridge.url", "");
    }

    public String bridgeKey() {
        return getConfig().getString("bridge.key", "");
    }

    public int timeoutSeconds() {
        return getConfig().getInt("bridge.timeout_seconds", 5);
    }

    public String serverName() {
        BridgeClient client = bridge;
        return client == null ? "" : client.connectedServerName();
    }

    public List<String> panelServers() {
        BridgeClient client = bridge;
        return client == null ? List.of() : client.panelServers();
    }

    public String resolvePlaceholders(OfflinePlayer player, String text) {
        try {
            Class<?> api = Class.forName("me.clip.placeholderapi.PlaceholderAPI");
            Method m = api.getMethod("setPlaceholders", OfflinePlayer.class, String.class);
            Object out = m.invoke(null, player, text);
            return out == null ? text : String.valueOf(out);
        } catch (Throwable e) {
            return text;
        }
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
