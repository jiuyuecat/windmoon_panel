package org.windmoon;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.LinkedHashMap;
import java.util.Map;
import org.junit.jupiter.api.Test;

class JsonTest {

    @Test
    void decodeAndEncodeRoundTrip() {
        Map<String, Object> frame = Json.decodeObject(
                "{\"op\":4,\"exec_op\":\"PLAYER_JOIN\",\"kick\":true,\"player\":{\"name\":\"张三\",\"ping\":12.5}}");
        assertNotNull(frame);
        assertEquals(4, frame.get("op"));
        assertEquals("PLAYER_JOIN", frame.get("exec_op"));
        assertEquals(Boolean.TRUE, frame.get("kick"));
        assertEquals("张三", Json.str(Map.of("name", "张三"), "name", ""));
        assertTrue(Json.bool(frame, "kick", false));
        assertTrue(Json.bool(frame, "missing", true));
        assertFalse(Json.bool(frame, "missing", false));
        assertEquals("默认", Json.str(frame, "missing", "默认"));

        String encoded = Json.encode(frame);
        assertEquals(frame, Json.decodeObject(encoded));
    }

    @Test
    void nonFiniteNumbersBecomeNull() {
        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("nan", Double.NaN);
        frame.put("inf", Double.POSITIVE_INFINITY);
        frame.put("fNaN", Float.NaN);
        frame.put("ok", 1.5);
        String encoded = Json.encode(frame);
        assertFalse(encoded.contains(":NaN"));
        assertFalse(encoded.contains(":Infinity"));
        Map<String, Object> decoded = Json.decodeObject(encoded);
        assertNull(decoded.get("nan"));
        assertNull(decoded.get("inf"));
        assertNull(decoded.get("fNaN"));
        assertEquals(1.5, decoded.get("ok"));
    }

    @Test
    void deeplyNestedInputDoesNotOverflowStack() {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < 200; i++) {
            sb.append("{\"a\":");
        }
        sb.append('1');
        for (int i = 0; i < 200; i++) {
            sb.append('}');
        }
        assertNull(Json.decodeObject(sb.toString()));
        assertNull(Json.decodeObject("[".repeat(100) + "]".repeat(100)));
        assertNull(Json.decodeObject("{坏帧"));
    }
}
