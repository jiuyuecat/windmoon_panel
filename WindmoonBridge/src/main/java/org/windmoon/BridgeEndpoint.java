package org.windmoon;

import java.net.URI;

final class BridgeEndpoint {
    private static final String DEFAULT_PATH = "/mc/bridge";

    private BridgeEndpoint() {
    }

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
            base = URI.create(raw);
        } catch (IllegalArgumentException e) {
            return null;
        }

        String host = base.getHost();
        if (host == null || host.isBlank()) {
            return null;
        }

        String scheme = base.getScheme() == null ? "ws" : base.getScheme().toLowerCase();
        scheme = switch (scheme) {
            case "http" -> "ws";
            case "https" -> "wss";
            default -> scheme;
        };

        String path = base.getPath();
        if (path == null || path.isBlank() || path.equals("/")) {
            path = DEFAULT_PATH;
        }
        if (!path.startsWith("/")) {
            path = "/" + path;
        }

        int port = base.getPort();
        String authority = port < 0 ? host : host + ":" + port;
        return URI.create(scheme + "://" + authority + path);
    }
}
