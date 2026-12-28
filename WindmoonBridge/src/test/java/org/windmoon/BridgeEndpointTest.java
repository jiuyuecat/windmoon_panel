package org.windmoon;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;

import java.net.URI;
import org.junit.jupiter.api.Test;

class BridgeEndpointTest {

    @Test
    void normalizesSchemeAndDefaultPath() {
        assertEquals(URI.create("ws://127.0.0.1:24770/mc/bridge"),
                BridgeEndpoint.of("ws://127.0.0.1:24770"));
        assertEquals(URI.create("wss://panel.example.com/mc/bridge"),
                BridgeEndpoint.of("https://panel.example.com/"));
        assertEquals(URI.create("ws://panel.example.com/mc/bridge"),
                BridgeEndpoint.of("panel.example.com"));
    }

    @Test
    void keepsQueryButDropsFragment() {
        URI uri = BridgeEndpoint.of("ws://127.0.0.1:24770/mc/bridge?session=abc#ignored");
        assertNotNull(uri);
        assertEquals("session=abc", uri.getRawQuery());
        assertNull(uri.getFragment());
        assertEquals("/mc/bridge", uri.getRawPath());
    }

    @Test
    void handlesIpv6Literal() {
        URI uri = BridgeEndpoint.of("ws://[::1]:24770/mc/bridge");
        assertNotNull(uri);
        assertEquals("[::1]", uri.getHost());
        assertEquals(24770, uri.getPort());
    }

    @Test
    void handlesNonAsciiAndNeverThrows() {
        URI nonAscii = BridgeEndpoint.of("ws://127.0.0.1:24770/桥");
        assertNotNull(nonAscii);
        assertEquals("/桥", nonAscii.getRawPath());
        assertNull(BridgeEndpoint.of("ws://127.0.0.1:24770/桥 a"));
        assertNull(BridgeEndpoint.of(""));
        assertNull(BridgeEndpoint.of(null));
        assertNull(BridgeEndpoint.of("ftp://127.0.0.1/mc/bridge"));
        assertNull(BridgeEndpoint.of("ws://127.0.0.1:99999/mc/bridge"));
        assertNull(BridgeEndpoint.of("ws:// host with space:24770"));
    }
}
