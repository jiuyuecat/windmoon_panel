package org.windmoon;

import java.net.URI;
import java.net.URISyntaxException;
import java.util.Locale;

final class BridgeEndpoint {
    private static final String DEFAULT_PATH = "/mc/bridge";

    private BridgeEndpoint() {
    }

    /**
     * 把 config.yml 里的 bridge.url 规范成能直接连的 ws(s) 地址；不合法返回 null，<b>绝不抛异常</b>。
     *
     * <p>调用方里有断线回调（onClose 拼日志时会现读地址），这里一旦往外抛，就会把后面的重连整个跳过去。
     */
    static URI of(String url) {
        String raw = url == null ? "" : url.trim();
        if (raw.isEmpty()) {
            return null;
        }
        if (!raw.contains("://")) {
            raw = "ws://" + raw;
        }

        URI base;
        try {
            base = new URI(raw);
        } catch (URISyntaxException e) {
            return null;
        }

        String scheme = base.getScheme() == null ? "ws" : base.getScheme().toLowerCase(Locale.ROOT);
        scheme = switch (scheme) {
            case "http" -> "ws";
            case "https" -> "wss";
            default -> scheme;
        };
        // JDK 的 WebSocket 客户端只认 ws / wss，别的 scheme 与其等到每次连接时失败，不如现在就判为地址无效
        if (!"ws".equals(scheme) && !"wss".equals(scheme)) {
            return null;
        }

        String host = base.getHost();
        if (host == null || host.isBlank()) {
            return null;
        }
        int port = base.getPort();
        if (port > 65535) {
            return null;
        }

        // IPv6 字面量：URI.getHost() 对带方括号的写法返回 "[::1]"，可以原样当 authority 用。
        // 不带方括号的裸 IPv6 在解析阶段就进不了 getHost()（上面已判为无效），所以这里不用再补括号。
        String authority = port < 0 ? host : host + ":" + port;

        String path = base.getRawPath();
        if (path == null || path.isBlank() || path.equals("/")) {
            path = DEFAULT_PATH;
        }
        if (!path.startsWith("/")) {
            path = "/" + path;
        }

        // query 原样带上（面板按 path 放行，不排斥 ?后面的东西）；
        // fragment 有意丢掉：JDK 的 WebSocket 构建器见到 fragment 会直接拒绝整个 URI，而且它本来也不会发到线上。
        try {
            // 用组件构造器而不是 URI.create(s) 拼：path / query 里的空格、中文等会被自动转义，不会抛 IllegalArgumentException
            return new URI(scheme, authority, path, base.getRawQuery(), null);
        } catch (URISyntaxException e) {
            return null;
        }
    }
}
