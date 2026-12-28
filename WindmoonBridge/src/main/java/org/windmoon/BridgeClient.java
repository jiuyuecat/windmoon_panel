package org.windmoon;

import io.papermc.paper.threadedregions.scheduler.ScheduledTask;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.WebSocket;
import java.net.http.WebSocketHandshakeException;
import java.nio.ByteBuffer;
import java.time.Duration;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionException;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/**
 * 面板 MC 桥的 WebSocket 客户端：连接、握手（Hello → Identify → IdentifySuccess）、心跳、退避重连、
 * 请求/回调表、发送帧。
 *
 * <p><b>线程模型</b>（改之前先看懂这一段）：
 * <ul>
 *   <li>JDK 的收帧线程只做拼帧，然后把整帧交给每条连接一条的串行队列
 *       （{@link SerialQueue}）。同一条连接的帧严格按顺序处理，但绝不在收帧线程上阻塞。</li>
 *   <li>面板下发的动作（{@code op=4}）再转交另一条串行队列：动作之间保持顺序，但跑命令要等 10 秒
 *       这种慢活不会堵住回调匹配和握手。</li>
 *   <li>每次 {@link #connect()} 新建一个 {@link Listener}；回调里都校验「这是不是当前这条连接的回调」，
 *       被顶掉 / 被作废的旧连接发来的任何东西一律忽略。</li>
 *   <li>生命周期状态（ws / ready / connecting / attempt / 定时任务）统一在 lifecycle 锁内改。</li>
 * </ul>
 */
final class BridgeClient {
    /** 面板拒绝密钥后关连接用的 close code（面板 bridge.py 里写死的值） */
    static final int CLOSE_BAD_TOKEN = 4001;
    /** 本地自造的回包错误码：连接断开导致在途请求落空。只进 Reply，不上线路 */
    static final String ERROR_DISCONNECTED = "DISCONNECTED";
    private static final String ERROR_NOT_CONNECTED = "NOT_CONNECTED";
    private static final String ERROR_TIMEOUT = "TIMEOUT";
    private static final String ERROR_SEND_FAILED = "SEND_FAILED";
    private static final String ERROR_INTERRUPTED = "INTERRUPTED";
    /** 一轮失败序列里前这么多次逐次记「将在 N 秒后重连」，看得出退避在变长；之后只靠汇总 */
    private static final int VERBOSE_ATTEMPTS = 3;
    /** 每连续失败这么多次记一条 INFO 汇总 */
    private static final int SUMMARY_EVERY = 20;
    /** 接收侧掉线判定：连续这么多个心跳周期一个帧都没收到（含 pong）就当对面已死 */
    private static final int SILENT_PERIODS = 2;

    private final WindmoonBridge plugin;
    private final ActionHandler actions;
    private final Object lifecycle = new Object();
    private final AtomicBoolean rejected = new AtomicBoolean(false);
    private final AtomicInteger failures = new AtomicInteger(0);
    private final AtomicReference<String> lastFailure = new AtomicReference<>("");
    /**
     * JDK 的 WebSocket 同一时刻只允许一个在途的文本发送，上一帧没写完就发下一帧会抛
     * IllegalStateException("Send pending")。进服 / 聊天 / 上报 / 心跳都从各自的线程往这里发，
     * 所以所有写出都经这把锁串起来，等上一帧写完再放行下一个。
     */
    private final Object sendLock = new Object();
    private final Map<String, CompletableFuture<Map<String, Object>>> pending = new ConcurrentHashMap<>();

    private volatile int heartbeatInterval = 30;
    private volatile String serverName = "";
    private volatile List<String> panelServers = List.of();
    /** 最近一次收到面板任何帧（含 ping/pong）的时刻，nanoTime；接收侧掉线判定看它 */
    private volatile long lastFrameNanos;

    // 下面这些只在 lifecycle 锁内改，锁外只做 volatile 读
    private volatile WebSocket ws;
    private volatile boolean ready;
    private volatile boolean shutdown;
    private volatile boolean connecting;
    private volatile Listener attempt;
    private volatile ScheduledTask reconnectTask;
    private volatile ScheduledTask heartbeatTask;
    private HttpClient http;

    BridgeClient(WindmoonBridge plugin, ActionHandler actions) {
        this.plugin = plugin;
        this.actions = actions;
    }

    boolean isReady() {
        return ready;
    }

    String connectedServerName() {
        return serverName;
    }

    List<String> panelServers() {
        return panelServers;
    }

    static List<String> readServers(Map<String, Object> frame) {
        if (frame.get("servers") instanceof List<?> list) {
            List<String> names = new ArrayList<>();
            for (Object item : list) {
                Object value = item instanceof Map<?, ?> map ? map.get("name") : item;
                String name = value == null ? "" : String.valueOf(value).trim();
                if (!name.isEmpty()) {
                    names.add(name);
                }
            }
            return List.copyOf(names);
        }
        return List.of();
    }

    boolean wasRejected() {
        return rejected.get();
    }

    // ------------------------------------------------------------------
    // 连接 / 断开 / 重连
    // ------------------------------------------------------------------

    void connect() {
        URI uri = BridgeEndpoint.of(plugin.bridgeUrl());
        Listener listener;
        HttpClient client;
        synchronized (lifecycle) {
            // ready / connecting 也在守卫里：排队的重连任务和显式重连前后脚到时，不能同时连出两条
            if (shutdown || ready || rejected.get() || connecting) {
                return;
            }
            if (uri == null) {
                plugin.getLogger().warning("面板 MC 桥地址无效或为空（config.yml 的 bridge.url 要是面板「MC 服务器」页给出的完整 ws:// 地址），不连接");
                return;
            }
            try {
                if (http == null) {
                    // 懒建：HttpClient 第一次初始化可能要拉起 SSL 上下文，别放在主线程的 onEnable 里做
                    http = HttpClient.newBuilder()
                            .connectTimeout(Duration.ofSeconds(Math.max(1, plugin.timeoutSeconds())))
                            .build();
                }
            } catch (Exception e) {
                plugin.getLogger().warning("创建 HTTP 客户端失败，无法连接面板 MC 桥: " + describe(e));
                return;
            }
            // 取本地引用：锁外再用 http 的话，可能撞上 disconnect() 把它置空
            client = http;
            connecting = true;
            listener = new Listener(uri);
            attempt = listener;
        }

        int n = failures.get() + 1;
        if (n == 1 || n % SUMMARY_EVERY == 0) {
            plugin.getLogger().info("正在连接面板 MC 桥（双向桥地址）" + uri + " …");
        }
        try {
            client.newWebSocketBuilder()
                    .connectTimeout(Duration.ofSeconds(Math.max(1, plugin.timeoutSeconds())))
                    .buildAsync(uri, listener)
                    .whenComplete((socket, err) -> {
                        if (err != null) {
                            // 握手没成功时 Listener 一个回调都收不到（连 onOpen 都没走到），失败只能从这里知道
                            listener.failed(err);
                        } else if (shutdown || attempt != listener) {
                            // 连上了但已经不需要（期间被 disconnect / reconnect 作废）：别占着面板那边的会话
                            socket.abort();
                        }
                    });
        } catch (RuntimeException e) {
            // buildAsync 正常只返回失败的 future；真同步抛了也得走同一条重连路，不能把异常漏到调度线程
            listener.failed(e);
        }
    }

    /**
     * 彻底停掉：取消重连与心跳、关 socket、让在途请求立刻失败、关掉 HttpClient。
     * 之后这个实例不能再连；要再连请另建一个（/wm reload 走的就是这条路）。
     *
     * @param reason 写进在途请求失败回包里的一句话
     */
    void disconnect(String reason) {
        WebSocket socket;
        ScheduledTask reconnect;
        ScheduledTask heartbeat;
        HttpClient client;
        synchronized (lifecycle) {
            if (shutdown) {
                return;
            }
            shutdown = true;
            socket = ws;
            ws = null;
            ready = false;
            connecting = false;
            reconnect = reconnectTask;
            reconnectTask = null;
            heartbeat = heartbeatTask;
            heartbeatTask = null;
            // 作废还没打开的那次尝试：whenComplete 看到 attempt 不是它就会把 socket abort 掉
            attempt = null;
            client = http;
            http = null;
        }
        Schedulers.cancel(reconnect);
        Schedulers.cancel(heartbeat);
        failAllPending(reason);
        if (socket != null) {
            try {
                socket.sendClose(1000, "plugin disabling");
            } catch (Exception ignored) {
            }
        }
        if (client != null) {
            // HttpClient 持有选择器线程和线程池；不关的话 PlugMan 这类热重载后它们会一直拽着插件的类加载器不放
            client.shutdownNow();
        }
    }

    /**
     * 管理员显式要求重连（/wm test 在被拒后用）：清掉「被拒」和失败计数，立刻从头连一次。
     * 已 {@link #disconnect} 的实例不能复用。
     */
    void reconnect() {
        WebSocket socket;
        ScheduledTask task;
        synchronized (lifecycle) {
            if (shutdown) {
                return;
            }
            rejected.set(false);
            failures.set(0);
            lastFailure.set("");
            ready = false;
            socket = ws;
            ws = null;
            task = reconnectTask;
            reconnectTask = null;
            attempt = null;
            connecting = false;
        }
        Schedulers.cancel(task);
        stopHeartbeat();
        if (socket != null) {
            try {
                socket.abort();
            } catch (Exception ignored) {
            }
        }
        failAllPending("正在重连面板");
        try {
            // 命令线程（主线程）上调用的：连接的脏活挪到异步线程
            Schedulers.async(plugin, this::connect);
        } catch (Throwable t) {
            plugin.getLogger().warning("安排面板 MC 桥重连失败: " + describe(t));
        }
    }

    /** 面板明确拒绝密钥时调用：记一条 WARN、停心跳、取消重连。幂等，只会记一次。 */
    void markRejected() {
        if (!rejected.compareAndSet(false, true)) {
            return;
        }
        stopHeartbeat();
        ScheduledTask task;
        synchronized (lifecycle) {
            task = reconnectTask;
            reconnectTask = null;
        }
        Schedulers.cancel(task);
        WebSocket socket = ws;
        if (socket != null) {
            // 回调比 close 帧先到：主动关掉这条刚被拒的连接，免得 close 帧丢了留个半开 socket
            try {
                socket.abort();
            } catch (Exception ignored) {
            }
        }
        plugin.getLogger().warning("面板拒绝了本服密钥（" + BridgeProtocol.ERROR_BAD_TOKEN + "），已停止重连 —— 请到面板「MC 服务器」页"
                + "重新生成密钥并更新 config.yml 的 bridge.key，然后执行 /wm reload（或 /wm test）重新连接");
    }

    /**
     * 排一次重连，返回这是第几次失败；没排（已停用 / 被拒 / 已经排着一个）返回 0。
     * 同一时刻最多排一个：onClose / onError / 握手失败 / 假死看门狗可能前后脚到，重复排会连出两条连接，
     * 把面板那边的会话顶来顶去。
     */
    private int scheduleReconnect() {
        long delay;
        int n;
        synchronized (lifecycle) {
            if (shutdown || rejected.get() || reconnectTask != null) {
                return 0;
            }
            n = failures.incrementAndGet();
            delay = backoffSeconds(n);
            reconnectTask = Schedulers.asyncLater(plugin, this::reconnectNow, delay);
        }
        if (n <= VERBOSE_ATTEMPTS || n % SUMMARY_EVERY == 0) {
            plugin.getLogger().info("将在 " + delay + " 秒后重连面板 MC 桥（第 " + n + " 次）");
        }
        return n;
    }

    private void reconnectNow() {
        synchronized (lifecycle) {
            reconnectTask = null;
        }
        connect();
    }

    /** 3×2ⁿ 秒退避，封顶 60 秒 */
    private static long backoffSeconds(int n) {
        return Math.min(60L, 3L * (1L << Math.min(5, n)));
    }

    /**
     * 连接失败的日志，严格限速 —— 面板停机期间每分钟都会失败一次，不能每次都刷屏：
     * <ul>
     *   <li>一轮连续失败的第 1 次记 WARN（带错误和「bridge.url 填成面板网页端口会一直连不上」的提示）；</li>
     *   <li>之后只有错误信息和上一次不同时才再记一条 WARN；</li>
     *   <li>每连续失败 {@value #SUMMARY_EVERY} 次记一条 INFO 汇总。</li>
     * </ul>
     * 连上并鉴权成功后计数清零（见 IdentifySuccess）。
     */
    private void noteConnectFailure(URI uri, String detail, int n) {
        // 第 n 次失败时 lastFailure 还是上一次的信息：n == 1 必记，之后只记变化的
        boolean changed = n == 1 || !detail.equals(lastFailure.get());
        if (changed) {
            lastFailure.set(detail);
            plugin.getLogger().warning("连接面板 MC 桥失败（双向桥地址 " + uri + "）: " + detail
                    + " —— 注意 bridge.url 要填桥的完整 ws:// 地址，填成面板网页端口会一直连不上");
        }
        if (n > 1 && n % SUMMARY_EVERY == 0) {
            plugin.getLogger().info("面板 MC 桥已连续连接失败 " + n + " 次，仍在重试，最近一次：" + detail);
        }
    }

    // ------------------------------------------------------------------
    // 发送 / 请求
    // ------------------------------------------------------------------

    boolean send(Map<String, Object> frame) {
        WebSocket socket = ws;
        if (socket == null) {
            return false;
        }
        try {
            return write(socket, Json.encode(frame));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        } catch (Exception e) {
            plugin.getLogger().warning("MC 桥发送失败: " + describe(e));
            return false;
        }
    }

    /**
     * 发一帧并同步等面板的 CallBack。任何原因没拿到有效回帧都返回 ok=false 的 Reply
     * （未连接 / 发送失败 / 超时 / 断线），调用方一律当「面板没答上」处理。
     */
    Reply call(Map<String, Object> frame, long timeoutSeconds) {
        WebSocket socket = ws;
        if (socket == null) {
            return new Reply(false, error(ERROR_NOT_CONNECTED, "面板 MC 桥未连接"));
        }

        String callbackId = UUID.randomUUID().toString().replace("-", "");
        frame.put("callback_id", callbackId);
        CompletableFuture<Map<String, Object>> future = new CompletableFuture<>();
        pending.put(callbackId, future);

        try {
            if (!write(socket, Json.encode(frame))) {
                return new Reply(false, error(ERROR_SEND_FAILED, "MC 桥发送失败（连接已断开或切换）"));
            }
            Map<String, Object> resp = future.get(Math.max(1L, timeoutSeconds), TimeUnit.SECONDS);
            // 面板的正常回帧把 kick / message 平铺在顶层、没有 success 字段；只有明确 success=false 或带 error 才算失败。
            // 断线时 failAllPending 给的是 success=false + error=DISCONNECTED，所以一定落到 ok=false。
            boolean ok = !Boolean.FALSE.equals(resp.get("success")) && resp.get("error") == null;
            return new Reply(ok, resp);
        } catch (TimeoutException e) {
            return new Reply(false, error(ERROR_TIMEOUT, "等待面板响应超时"));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Reply(false, error(ERROR_INTERRUPTED, "等待面板响应时被中断"));
        } catch (Exception e) {
            return new Reply(false, error(ERROR_SEND_FAILED, e.getClass().getSimpleName() + ": " + e.getMessage()));
        } finally {
            pending.remove(callbackId);
        }
    }

    /** 串行写出一帧文本，等它真正写完才返回（原因见 {@link #sendLock}）。 */
    private boolean write(WebSocket socket, String text) throws Exception {
        synchronized (sendLock) {
            if (socket != ws) {
                return false;
            }
            int timeout = Math.max(1, plugin.timeoutSeconds());
            CompletableFuture<WebSocket> sent;
            try {
                sent = socket.sendText(text, true);
                sent.get(timeout, TimeUnit.SECONDS);
            } catch (TimeoutException e) {
                // 写不出去说明内核发送缓冲满了、对面不读 —— 多半已经假死，交给心跳看门狗去断
                throw new IOException("一帧 " + timeout + " 秒还没写完（面板不读数据，连接可能已假死）");
            }
            return true;
        }
    }

    private void failAllPending(String reason) {
        for (CompletableFuture<Map<String, Object>> future : pending.values()) {
            // 用一帧 success=false / error=DISCONNECTED 来完成：call() 据此判 ok=false，
            // 登录闸门就会走「面板没答上」的分支（按 bind.fail_closed 踢或放行并补问），而不是被当成面板放行
            future.complete(error(ERROR_DISCONNECTED, reason));
        }
        pending.clear();
    }

    private static Map<String, Object> error(String code, String message) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("success", false);
        out.put("error", code);
        out.put("message", message);
        return out;
    }

    // ------------------------------------------------------------------
    // 心跳与接收侧掉线判定
    // ------------------------------------------------------------------

    private void startHeartbeat() {
        stopHeartbeat();
        long period = Math.max(5, heartbeatInterval);
        synchronized (lifecycle) {
            if (shutdown) {
                return;
            }
            heartbeatTask = Schedulers.asyncTimer(plugin, this::heartbeat, period, period);
        }
    }

    private void stopHeartbeat() {
        ScheduledTask task;
        synchronized (lifecycle) {
            task = heartbeatTask;
            heartbeatTask = null;
        }
        Schedulers.cancel(task);
    }

    /**
     * 定时心跳：发一帧 op=2 给面板续命，再发一个 WebSocket 协议层的 ping。
     *
     * <p>面板对 op=2 不回任何东西，空闲时也根本不会主动发帧 —— 只数应用帧的话空闲连接会被误判成掉线。
     * 所以活性要靠 pong 来证明：面板的 websockets 库收到 ping 必回 pong。连续 {@value #SILENT_PERIODS}
     * 个心跳周期一个帧都没收到（应用帧、ping、pong 都算），就当连接假死，主动断开重连。
     */
    private void heartbeat() {
        WebSocket socket = ws;
        if (socket == null || !ready) {
            return;
        }
        send(Map.of("op", BridgeProtocol.OP_HEARTBEAT));
        try {
            // 只发不等：pong 走 onPong 回来，发不出去很快也会有 onClose / onError
            socket.sendPing(ByteBuffer.wrap(new byte[]{1})).exceptionally(error -> null);
        } catch (Exception ignored) {
        }

        long period = Math.max(5, heartbeatInterval);
        long silentNanos = System.nanoTime() - lastFrameNanos;
        long limit = TimeUnit.SECONDS.toNanos(SILENT_PERIODS * period);
        if (silentNanos >= limit) {
            plugin.getLogger().warning("已经 " + TimeUnit.NANOSECONDS.toSeconds(silentNanos) + " 秒没收到面板 MC 桥的任何帧"
                    + "（上限 " + SILENT_PERIODS * period + " 秒），判定连接已假死，主动断开重连");
            // 先清状态再 abort：abort 之后 JDK 还会补一次 onError，那时 ws 已置空，会被当成「不是当前连接的回调」忽略，
            // 免得同一次假死既记看门狗的 WARN 又记一条「与面板的 MC 桥断开」
            Listener current = attempt;
            if (current != null) {
                current.stale();
            }
            socket.abort();
        }
    }

    // ------------------------------------------------------------------
    // 收帧
    // ------------------------------------------------------------------

    /** 处理一整帧。只从该连接的串行队列里调，所以同一条连接的帧一定按顺序进来。 */
    private void handleFrame(Listener from, String raw) {
        Map<String, Object> frame = Json.decodeObject(raw);
        if (frame == null) {
            plugin.getLogger().warning("收到无法解析的桥帧: " + shorten(raw));
            return;
        }

        int op = frame.get("op") instanceof Number n ? n.intValue() : -1;
        switch (op) {
            case BridgeProtocol.OP_HELLO -> {
                if (!from.isCurrent()) {
                    return;
                }
                if (frame.get("interval") instanceof Number n) {
                    heartbeatInterval = Math.max(5, n.intValue() - 10);
                }
                plugin.getLogger().info("面板版本 " + frame.get("version") + "，心跳 " + heartbeatInterval + " 秒一次");
                identify();
            }
            case BridgeProtocol.OP_IDENTIFY -> plugin.getLogger().warning(
                    "面板发来了 Identify(op=" + BridgeProtocol.OP_IDENTIFY + ")，按协议这一帧该由插件发给面板，已忽略");
            case BridgeProtocol.OP_HEARTBEAT -> {
            }
            case BridgeProtocol.OP_IDENTIFY_SUCCESS -> {
                if (!from.isCurrent()) {
                    // 在队列里排队期间连接已经换 / 断了：别把旧连接的就绪状态写进当前连接
                    return;
                }
                serverName = String.valueOf(frame.getOrDefault("server_name", ""));
                panelServers = readServers(frame);
                ready = true;
                from.everReady = true;
                failures.set(0);
                lastFailure.set("");
                plugin.getLogger().info("MC 桥鉴权通过，面板识别本服为「" + serverName + "」（服务器清单 "
                        + panelServers.size() + " 项）");
                startHeartbeat();
                plugin.onBridgeReady(this);
            }
            case BridgeProtocol.OP_PACKET -> {
                String execOp = Json.str(frame, "exec_op", "");
                // 动作放到这条连接的动作队列里：保持顺序，但不在收帧 / 解帧线程上跑（跑命令要等 10 秒）
                from.actionQueue.execute(() -> {
                    if (from.isCurrent()) {
                        actions.onAction(execOp, frame);
                    }
                });
            }
            case BridgeProtocol.OP_CALLBACK -> {
                if (BridgeProtocol.ERROR_BAD_TOKEN.equals(frame.get("error"))) {
                    // 密钥不对时面板先回这帧（callback_id 是空串，按 id 找不到在途请求），再以 4001 关连接；
                    // 得在这里单独认出来，否则会当成一帧没人认领的回包丢掉、然后无限重连
                    markRejected();
                }
                String callbackId = Json.str(frame, "callback_id", "");
                CompletableFuture<Map<String, Object>> future = callbackId.isEmpty() ? null : pending.remove(callbackId);
                if (future != null) {
                    future.complete(frame);
                }
            }
            default -> plugin.getLogger().warning("收到未知 op=" + op);
        }
    }

    private void identify() {
        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("op", BridgeProtocol.OP_IDENTIFY);
        frame.put("token", plugin.bridgeKey());
        frame.put("plugin_version", plugin.getPluginMeta().getVersion());
        Map<String, Object> caps = new LinkedHashMap<>();
        caps.put("papi", plugin.hasPlaceholderApi());
        caps.put("command", true);
        caps.put("chat", true);
        frame.put("capabilities", caps);
        send(frame);
    }

    // ------------------------------------------------------------------
    // 工具
    // ------------------------------------------------------------------

    /** 把异常写成一行人能看懂的话：剥掉 CompletionException / ExecutionException 的包装，握手失败带上 HTTP 状态码 */
    private static String describe(Throwable err) {
        Throwable t = err;
        while ((t instanceof CompletionException || t instanceof ExecutionException) && t.getCause() != null) {
            t = t.getCause();
        }
        String text = t.getClass().getSimpleName() + (t.getMessage() == null ? "" : ": " + t.getMessage());
        if (t instanceof WebSocketHandshakeException h && h.getResponse() != null) {
            // JDK 的异常文本只有一句「HTTP upgrade handshake failed」，带上状态码才知道是 404（路径 / 端口不对）还是别的
            text += "（HTTP " + h.getResponse().statusCode() + "）";
        }
        return text;
    }

    private static String shorten(String s) {
        return s == null ? "" : (s.length() > 200 ? s.substring(0, 200) + "…" : s);
    }

    static final class Reply {
        final boolean ok;
        final Map<String, Object> data;

        Reply(boolean ok, Map<String, Object> data) {
            this.ok = ok;
            this.data = data == null ? Map.of() : data;
        }

        String str(String key, String def) {
            return Json.str(data, key, def);
        }

        boolean bool(String key, boolean def) {
            return Json.bool(data, key, def);
        }
    }

    interface ActionHandler {
        void onAction(String execOp, Map<String, Object> frame);
    }

    /**
     * 每条连接一条的串行队列：任务按提交顺序、一个跑完再跑下一个，全部在异步线程上执行，
     * 绝不在提交者（JDK 收帧线程）的线程上跑 —— 否则收帧线程又会被慢动作堵住。
     */
    private final class SerialQueue {
        private final Deque<Runnable> queue = new ArrayDeque<>();
        private boolean draining;

        void execute(Runnable task) {
            boolean start;
            synchronized (queue) {
                queue.add(task);
                start = !draining;
                draining = true;
            }
            if (!start) {
                return;
            }
            try {
                Schedulers.async(plugin, this::drain);
            } catch (Throwable t) {
                // 插件已停用等情况调度器会拒收：队列里的东西没地方跑了，直接丢
                clear();
            }
        }

        void clear() {
            synchronized (queue) {
                queue.clear();
                draining = false;
            }
        }

        private void drain() {
            while (true) {
                Runnable task;
                synchronized (queue) {
                    task = queue.poll();
                    if (task == null) {
                        draining = false;
                        return;
                    }
                }
                try {
                    task.run();
                } catch (Throwable t) {
                    plugin.getLogger().warning("处理桥帧队列出错: " + describe(t));
                }
            }
        }
    }

    /** 一次连接尝试。每次 {@link #connect()} 新建一个；它只认自己是「当前连接」时的回调。 */
    private final class Listener implements WebSocket.Listener {
        private final URI uri;
        private final StringBuilder buffer = new StringBuilder();
        private final SerialQueue frames = new SerialQueue();
        private final SerialQueue actionQueue = new SerialQueue();
        /** onClose / onError / 握手失败 / 假死 只允许其中一条路生效 */
        private final AtomicBoolean settled = new AtomicBoolean(false);
        private volatile boolean everReady;

        Listener(URI uri) {
            this.uri = uri;
        }

        /** 这条连接是否仍是当前连接且还开着 */
        boolean isCurrent() {
            return !shutdown && attempt == this && ws != null;
        }

        @Override
        public void onOpen(WebSocket socket) {
            synchronized (lifecycle) {
                if (shutdown || attempt != this) {
                    // open 之前就被作废了（disconnect / reload / reconnect）：别占着面板那边的会话
                    socket.abort();
                    return;
                }
                ws = socket;
                connecting = false;
            }
            lastFrameNanos = System.nanoTime();
            socket.request(1L);
            plugin.getLogger().info("已连接面板 MC 桥，等待握手…");
        }

        @Override
        public CompletionStage<?> onText(WebSocket socket, CharSequence data, boolean last) {
            // 不是当前这条连接的回调就忽略（被顶掉 / 已作废的旧连接的尾巴）
            if (socket != ws) {
                socket.request(1L);
                return null;
            }
            lastFrameNanos = System.nanoTime();
            buffer.append(data);
            if (!last) {
                socket.request(1L);
                return null;
            }

            String raw = buffer.toString();
            buffer.setLength(0);
            frames.execute(() -> handleFrame(Listener.this, raw));
            socket.request(1L);
            return null;
        }

        @Override
        public CompletionStage<?> onPing(WebSocket socket, ByteBuffer message) {
            touch(socket);
            return null;
        }

        @Override
        public CompletionStage<?> onPong(WebSocket socket, ByteBuffer message) {
            touch(socket);
            return null;
        }

        /** ping / pong 也占 request 的额度，必须补回去（与 Listener 默认实现一致），否则收几个 pong 连接就不动了 */
        private void touch(WebSocket socket) {
            if (socket == ws) {
                lastFrameNanos = System.nanoTime();
            }
            socket.request(1L);
        }

        @Override
        public CompletionStage<?> onClose(WebSocket socket, int code, String reason) {
            if (socket != ws) {
                return null;
            }
            boolean badToken = code == BridgeClient.CLOSE_BAD_TOKEN;
            String what = badToken
                    ? "面板拒绝密钥（" + reason + "）"
                    : (reason == null || reason.isBlank() ? "连接已关闭" : reason);
            drop(what, "code " + code, badToken);
            return null;
        }

        @Override
        public void onError(WebSocket socket, Throwable error) {
            if (socket != ws) {
                return;
            }
            drop("连接出错: " + describe(error), "", false);
        }

        /** 握手阶段失败：TCP 没连上 / 升级请求被拒 */
        void failed(Throwable err) {
            drop(describe(err), "", false);
        }

        /** 接收侧判定假死，主动放弃 */
        void stale() {
            drop("超过心跳上限没收到面板任何帧", "", false);
        }

        /**
         * 这条连接到此为止。清状态、让在途请求失败、按情况重连 —— 整个方法绝不抛异常，
         * 因为它是从 JDK 的回调里调的，抛出去就没人排重连了。
         *
         * @param detail   给日志和在途请求看的一句话
         * @param codeText close code 的文字（没有就传空串）
         * @param badToken 是否为面板拒绝密钥
         */
        private void drop(String detail, String codeText, boolean badToken) {
            ScheduledTask heartbeat;
            boolean established = everReady;
            synchronized (lifecycle) {
                // 同一次断开可能从好几条路来，只认第一条；不是当前连接的尝试直接算了（状态已是别人的）
                if (!settled.compareAndSet(false, true) || attempt != this) {
                    return;
                }
                ws = null;
                ready = false;
                connecting = false;
                heartbeat = heartbeatTask;
                heartbeatTask = null;
            }
            Schedulers.cancel(heartbeat);
            failAllPending(detail);
            if (badToken) {
                markRejected();
            }
            if (shutdown || rejected.get()) {
                return;
            }

            int n = scheduleReconnect();
            if (n == 0) {
                return;
            }
            String how = codeText.isEmpty() ? "" : " (" + codeText + ")";
            if (established) {
                // 之前是好好的：这是新的一轮，断开本身值得记一条
                plugin.getLogger().warning("与面板的 MC 桥断开（双向桥地址 " + uri + "）: " + detail + how
                        + " —— 地址来自 config.yml 的 bridge.url，填成面板网页端口会一直连不上");
            } else {
                // 连上了但没走到鉴权成功就断了，和连不上是一回事：按连接失败计，日志走同一套限速
                noteConnectFailure(uri, detail + how, n);
            }
        }
    }
}
