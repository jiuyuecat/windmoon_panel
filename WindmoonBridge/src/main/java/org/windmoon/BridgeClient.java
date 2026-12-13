package org.windmoon;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.WebSocket;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.Map.Entry;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

final class BridgeClient {
    private final WindmoonBridge plugin;
    private volatile WebSocket ws;
    private volatile boolean ready = false;
    private volatile boolean shutdown = false;
    private final AtomicBoolean rejected = new AtomicBoolean(false);
    private final AtomicInteger failures = new AtomicInteger(0);
    private volatile int heartbeatInterval = 30;
    private volatile String serverName = "";
    private volatile List<String> panelServers = List.of();
    private final Map<String, CompletableFuture<Map<String, Object>>> pending = new ConcurrentHashMap<>();
    private final ActionHandler actions;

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

    void connect() {
        if (shutdown || ready) {
            return;
        }
        URI uri = bridgeUri();
        if (uri == null) {
            plugin.getLogger().warning("面板 MC 桥地址无效或为空（config.yml 的 bridge.url 要是面板「MC 服务器」页给出的完整 ws:// 地址），不连接");
            return;
        }

        plugin.getLogger().info("正在连接面板 MC 桥（双向桥地址）" + uri + " …");
        HttpClient http = HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(Math.max(1, plugin.timeoutSeconds())))
                .build();
        http.newWebSocketBuilder()
                .connectTimeout(Duration.ofSeconds(Math.max(1, plugin.timeoutSeconds())))
                .buildAsync(uri, new Listener())
                .whenComplete((socket, err) -> {
                    if (err != null) {
                        plugin.getLogger().warning("连接面板 MC 桥失败（双向桥地址 " + uri + "）: " + err.getMessage()
                                + " —— 注意 bridge.url 要填桥的完整 ws:// 地址，填成面板网页端口会一直连不上");
                        scheduleReconnect();
                    }
                });
    }

    void disconnect() {
        shutdown = true;
        WebSocket socket = ws;
        ws = null;
        ready = false;
        if (socket != null) {
            try {
                socket.sendClose(1000, "plugin disabling");
            } catch (Exception ignored) {
            }
        }
        failAllPending("插件已卸载");
    }

    void reconnect() {
        shutdown = false;
        rejected.set(false);
        failures.set(0);
        ready = false;
        WebSocket socket = ws;
        ws = null;
        if (socket != null) {
            try {
                socket.sendClose(1000, "reconnect");
            } catch (Exception ignored) {
            }
        }
        connect();
    }

    private URI bridgeUri() {
        return BridgeEndpoint.of(plugin.bridgeUrl());
    }

    private void scheduleReconnect() {
        if (shutdown || rejected.get()) {
            return;
        }
        int n = failures.incrementAndGet();
        long delay = Math.min(60L, 3L * (1L << Math.min(5, n)));
        plugin.getLogger().info("将在 " + delay + " 秒后重连面板 MC 桥（第 " + n + " 次）");
        Schedulers.asyncLater(plugin, this::connect, delay);
    }

    boolean send(Map<String, Object> frame) {
        WebSocket socket = ws;
        if (socket == null) {
            return false;
        }
        try {
            socket.sendText(Json.encode(frame), true);
            return true;
        } catch (Exception e) {
            plugin.getLogger().warning("MC 桥发送失败: " + e.getMessage());
            return false;
        }
    }

    Reply call(Map<String, Object> frame, long timeoutSeconds) {
        WebSocket socket = ws;
        if (socket == null) {
            return new Reply(false, Map.of("message", "面板 MC 桥未连接"));
        }

        String callbackId = UUID.randomUUID().toString().replace("-", "");
        frame.put("callback_id", callbackId);
        CompletableFuture<Map<String, Object>> future = new CompletableFuture<>();
        pending.put(callbackId, future);

        Reply failed;
        try {
            socket.sendText(Json.encode(frame), true);
            Map<String, Object> resp = future.get(Math.max(1L, timeoutSeconds), TimeUnit.SECONDS);
            boolean ok = !Boolean.FALSE.equals(resp.get("success")) && resp.get("error") == null;
            return new Reply(ok, resp);
        } catch (TimeoutException e) {
            return new Reply(false, Map.of("message", "等待面板响应超时"));
        } catch (Exception e) {
            failed = new Reply(false, Map.of("message", e.getClass().getSimpleName() + ": " + e.getMessage()));
        } finally {
            pending.remove(callbackId);
        }
        return failed;
    }

    private void failAllPending(String reason) {
        for (Entry<String, CompletableFuture<Map<String, Object>>> e : pending.entrySet()) {
            e.getValue().complete(Map.of("_failed", reason));
        }
        pending.clear();
    }

    private void handleFrame(String raw) {
        Map<String, Object> frame = Json.decodeObject(raw);
        if (frame == null) {
            plugin.getLogger().warning("收到无法解析的桥帧: " + shorten(raw));
            return;
        }

        int op = frame.get("op") instanceof Number n ? n.intValue() : -1;
        switch (op) {
            case BridgeProtocol.OP_HELLO -> {
                if (frame.get("interval") instanceof Number n) {
                    heartbeatInterval = Math.max(5, n.intValue() - 10);
                }
                plugin.getLogger().info("面板版本 " + frame.get("version") + "，心跳 " + heartbeatInterval + " 秒一次");
                identify();
            }
            case BridgeProtocol.OP_IDENTIFY -> plugin.getLogger().warning("收到未知 op=" + op);
            case BridgeProtocol.OP_HEARTBEAT -> {
            }
            case BridgeProtocol.OP_IDENTIFY_SUCCESS -> {
                serverName = String.valueOf(frame.getOrDefault("server_name", ""));
                panelServers = readServers(frame);
                ready = true;
                failures.set(0);
                plugin.getLogger().info("✅ MC 桥鉴权通过，面板识别本服为「" + serverName + "」（服务器清单 "
                        + panelServers.size() + " 项）");
                startHeartbeat();
                onBridgeReady();
            }
            case BridgeProtocol.OP_PACKET -> {
                String execOp = String.valueOf(frame.getOrDefault("exec_op", ""));
                actions.onAction(execOp, frame);
            }
            case BridgeProtocol.OP_CALLBACK -> {
                String callbackId = String.valueOf(frame.getOrDefault("callback_id", ""));
                CompletableFuture<Map<String, Object>> future = pending.remove(callbackId);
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

    private void startHeartbeat() {
        Schedulers.asyncTimer(plugin, () -> send(Map.of("op", BridgeProtocol.OP_HEARTBEAT)), 5L, Math.max(5, heartbeatInterval));
    }

    private void onBridgeReady() {
        plugin.onBridgeReady();
    }

    void markRejected() {
        rejected.set(true);
    }

    private static String shorten(String s) {
        return s == null ? "" : (s.length() > 200 ? s.substring(0, 200) + "…" : s);
    }

    static byte[] utf8(String s) {
        return s.getBytes(StandardCharsets.UTF_8);
    }

    interface ActionHandler {
        void onAction(String execOp, Map<String, Object> frame);
    }

    private final class Listener implements WebSocket.Listener {
        private final StringBuilder buffer = new StringBuilder();

        @Override
        public void onOpen(WebSocket socket) {
            ws = socket;
            socket.request(1L);
            plugin.getLogger().info("已连接面板 MC 桥，等待握手…");
        }

        @Override
        public CompletionStage<?> onText(WebSocket socket, CharSequence data, boolean last) {
            buffer.append(data);
            if (!last) {
                socket.request(1L);
                return null;
            }

            String raw = buffer.toString();
            buffer.setLength(0);
            try {
                handleFrame(raw);
            } catch (Exception e) {
                plugin.getLogger().warning("处理桥帧出错: " + e.getClass().getSimpleName() + ": " + e.getMessage());
            }
            socket.request(1L);
            return null;
        }

        @Override
        public CompletionStage<?> onClose(WebSocket socket, int code, String reason) {
            ready = false;
            ws = null;
            failAllPending("连接已关闭");
            if (shutdown) {
                return null;
            }
            if (rejected.get()) {
                plugin.getLogger().warning("面板拒绝了本服密钥（" + reason
                        + "），停止重连 —— 请到面板「MC 服务器」页核对密钥后 /wm reload");
                return null;
            }
            plugin.getLogger().warning("与面板的 MC 桥断开（双向桥地址 " + bridgeUri() + "）: " + reason
                    + " (code " + code + ") —— 地址来自 config.yml 的 bridge.url，填成面板网页端口会一直连不上");
            scheduleReconnect();
            return null;
        }

        @Override
        public void onError(WebSocket socket, Throwable error) {
            ready = false;
            ws = null;
            failAllPending("连接出错: " + error.getMessage());
            if (!shutdown && !rejected.get()) {
                plugin.getLogger().warning("MC 桥出错: " + error.getMessage());
                scheduleReconnect();
            }
        }
    }

    static final class Reply {
        final boolean ok;
        final Map<String, Object> data;

        Reply(boolean ok, Map<String, Object> data) {
            this.ok = ok;
            this.data = data == null ? Map.of() : data;
        }

        String str(String key, String def) {
            Object v = data.get(key);
            return v == null ? def : String.valueOf(v);
        }

        boolean bool(String key, boolean def) {
            Object v = data.get(key);
            if (v instanceof Boolean b) {
                return b;
            }
            return v == null ? def : Boolean.parseBoolean(String.valueOf(v));
        }
    }
}
