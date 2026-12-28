package org.windmoon;

import io.papermc.paper.threadedregions.scheduler.ScheduledTask;
import java.lang.reflect.Method;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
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
    /**
     * 本插件自己注册的 ez-statistic 扩展。onDisable 时要注销：PlugMan 这类热重载只换插件的 jar，
     * PlaceholderAPI 还在，不注销的话它会一直拽着旧类加载器里的那个实例。
     */
    private volatile EzStatisticExpansion ezExpansion;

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
        stopBridge("插件已关闭");
        unregisterEzStatisticExpansion();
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
                ezExpansion = expansion;
                getLogger().info("已独立注册 ez-statistic 统计占位符扩展（无需 EasyBot）");
            } else {
                getLogger().warning("ez-statistic 统计占位符扩展注册失败，跳过（不影响桥插件核心功能）");
            }
        } catch (Throwable t) {
            getLogger().warning("注册 ez-statistic 统计占位符扩展时出错: "
                    + t.getClass().getSimpleName() + ": " + t.getMessage());
        }
    }

    /** 只注销自己注册的那个：跳过注册（已有同名扩展）的情况下 ezExpansion 为 null，不会把别人的摘掉 */
    private void unregisterEzStatisticExpansion() {
        EzStatisticExpansion expansion = ezExpansion;
        ezExpansion = null;
        if (expansion == null) {
            return;
        }
        try {
            if (expansion.unregister()) {
                getLogger().info("已注销 ez-statistic 统计占位符扩展");
            }
        } catch (Throwable t) {
            getLogger().warning("注销 ez-statistic 统计占位符扩展时出错: "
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
            BridgeActions actions = new BridgeActions(this);
            BridgeClient client = new BridgeClient(this, actions);
            actions.attach(client);
            bridge = client;
            Schedulers.async(this, client::connect);
        } else {
            getLogger().warning("面板 MC 桥地址或服务器密钥还没填，跳过连接 —— 请到面板「MC 服务器」页添加服务器，把给出的地址和密钥填进 config.yml 的 bridge.url / bridge.key");
        }
    }

    /**
     * 停桥并把 {@code bridge} 置空：之后所有 {@link #bridge()} 的调用方都看得到「现在没有桥」，
     * 不会往一个已经停掉的客户端上发。
     */
    private void stopBridge(String reason) {
        BridgeClient client = bridge;
        bridge = null;
        if (client != null) {
            client.disconnect(reason);
        }
    }

    public void restartBridge() {
        // 先把旧客户端停干净（取消它排着的重连、关它的 HttpClient），再建新的。
        // 否则旧客户端排队的重连任务会在新客户端连上之后再连出一条，把面板那边的会话顶掉。
        stopBridge("桥正在重连");
        startBridge();
    }

    BridgeClient bridge() {
        return bridge;
    }

    public boolean hasPlaceholderApi() {
        return papiAvailable;
    }

    /** 某条连接握手完成：立即补发一次状态和插件清单，面板那边不用等下一个上报周期 */
    void onBridgeReady(BridgeClient client) {
        withSnapshot(client, this::sendServerState, this::sendPluginList);
    }

    void bridgeHandlePreLogin(Map<String, Object> frame, AsyncPlayerPreLoginEvent event) {
        String playerName = event.getName();
        BridgeClient client = bridge;
        // 只有面板明确回了「放行 / 踢」才算拿到判定。未连接、超时、发送失败、断线（回包 error=DISCONNECTED）
        // 全是 ok=false，一律走下面「拿不到判定」的分支，按 bind.fail_closed 踢或放行并补问。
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
                    kickPlayer(playerName, message);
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
        if (kickMessage != null && !kickMessage.isBlank()) {
            kickPlayer(playerName, kickMessage);
        }
    }

    /** 按名字踢人：查玩家（getPlayerExact）要在全局区域线程上做，踢人要在玩家自己的线程上做 */
    private void kickPlayer(String playerName, String reason) {
        Schedulers.global(this, () -> {
            Player player = Bukkit.getPlayerExact(playerName);
            if (player != null) {
                Schedulers.forPlayer(this, player, () -> player.kick(LegacyText.parse(reason)));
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
            withSnapshot(client, this::sendServerState);
        } catch (Exception e) {
            getLogger().warning("状态上报出错: " + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    private interface FrameSender {
        void send(BridgeClient client, StatusPayload.Snapshot snapshot);
    }

    /**
     * 状态类帧的统一走法：先在全局区域线程上取快照（在线名单、TPS、MSPT、ping —— 要么遍历在线玩家、
     * 要么读服务端状态，不能在异步线程上做，遍历时撞上并发进退服还会 CME 把周期任务带停），
     * 再回异步线程拼帧发送（CPU 温度可能要拉 PowerShell，不能占着主线程）。
     */
    private void withSnapshot(BridgeClient client, FrameSender... senders) {
        Schedulers.global(this, () -> {
            try {
                if (!client.isReady()) {
                    return;
                }
                StatusPayload.Snapshot snapshot = StatusPayload.snapshot();
                Schedulers.async(this, () -> {
                    for (FrameSender sender : senders) {
                        sender.send(client, snapshot);
                    }
                });
            } catch (Exception e) {
                getLogger().warning("采集服务器状态出错: " + e.getClass().getSimpleName() + ": " + e.getMessage());
            }
        });
    }

    /** 异步线程上调用。值为 -1 或读取失败的指标不写进帧（不是发 -1），面板据此区分「没这个指标」。 */
    private void sendServerState(BridgeClient client, StatusPayload.Snapshot snapshot) {
        if (!client.isReady()) {
            return;
        }
        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("op", BridgeProtocol.OP_PACKET);
        frame.put("exec_op", BridgeProtocol.EXEC_SERVER_STATE_CHANGED);
        frame.put("callback_id", "");
        frame.put("token", bridgeKey());
        frame.put("players", String.join(",", snapshot.players()));
        frame.put("online", snapshot.online());
        frame.put("max", snapshot.max());
        putIfPositive(frame, "tps", snapshot.tps());
        frame.put("motd", snapshot.motd());
        frame.put("core", snapshot.core());
        frame.put("version", snapshot.version());
        double[] mspt = snapshot.mspt();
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
        int[] ping = snapshot.ping();
        if (ping != null) {
            frame.put("ping_min", ping[0]);
            frame.put("ping_avg", ping[1]);
            frame.put("ping_max", ping[2]);
        }
        frame.put("profile", StatusPayload.profile(this));
        client.send(frame);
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
            withSnapshot(client, this::sendPluginList);
        } catch (Exception e) {
            getLogger().warning("插件清单上报出错: " + e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    /** 异步线程上调用。 */
    private void sendPluginList(BridgeClient client, StatusPayload.Snapshot snapshot) {
        if (!client.isReady()) {
            return;
        }
        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("op", BridgeProtocol.OP_PACKET);
        frame.put("exec_op", BridgeProtocol.EXEC_PLUGIN_LIST);
        frame.put("callback_id", "");
        frame.put("token", bridgeKey());
        frame.put("plugins", StatusPayload.pluginList());
        frame.put("online", snapshot.online());
        client.send(frame);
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
}
