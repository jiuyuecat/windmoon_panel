package org.windmoon;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Map.Entry;

/**
 * 手写的 JSON 编解码，不依赖 Gson 等外部库。
 *
 * <p>只实现桥协议用得到的子集：对象（键一律转成字符串）、数组、字符串、数字、布尔、null。
 * 解码时整数优先给 {@code Integer}，超出 int 范围给 {@code Long}，带小数或指数的给 {@code Double}。
 */
final class Json {
    /**
     * 解码时的嵌套深度上限。面板是可信对端，但一帧坏数据（或被截断后畸形重排的帧）如果嵌套得很深，
     * 递归下降解析会把栈打穿成 StackOverflowError —— 那是 Error 不是异常，外层 catch (RuntimeException) 拦不住，
     * 会直接把收帧线程炸掉。给个远超正常帧结构的上限，超了就当解析失败。
     */
    private static final int MAX_DEPTH = 64;

    private Json() {
    }

    // ------------------------------------------------------------------
    // 解码后取值（全插件唯一的实现，别处不要再各写一份）
    // ------------------------------------------------------------------

    /** 从解码后的帧里取字符串：缺键或 null 用默认值，其余按 String.valueOf。 */
    static String str(Map<String, ?> frame, String key, String def) {
        if (frame == null) {
            return def;
        }
        Object v = frame.get(key);
        return v == null ? def : String.valueOf(v);
    }

    /** 从解码后的帧里取布尔：JSON 的 true/false 直接用，其它类型按字符串解析，缺键或 null 用默认值。 */
    static boolean bool(Map<String, ?> frame, String key, boolean def) {
        if (frame == null) {
            return def;
        }
        Object v = frame.get(key);
        if (v instanceof Boolean b) {
            return b;
        }
        return v == null ? def : Boolean.parseBoolean(String.valueOf(v));
    }

    // ------------------------------------------------------------------
    // 编码
    // ------------------------------------------------------------------

    static String encode(Object value) {
        StringBuilder sb = new StringBuilder(128);
        write(sb, value, 0);
        return sb.toString();
    }

    private static void write(StringBuilder sb, Object v, int depth) {
        // 编码侧也设个上限：往帧里塞了自引用的结构时，与其栈溢出不如就地截断成 null
        if (depth > MAX_DEPTH) {
            sb.append("null");
            return;
        }
        if (v == null) {
            sb.append("null");
        } else if (v instanceof Map<?, ?> map) {
            sb.append('{');
            boolean first = true;
            for (Entry<?, ?> e : map.entrySet()) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                writeString(sb, String.valueOf(e.getKey()));
                sb.append(':');
                write(sb, e.getValue(), depth + 1);
            }
            sb.append('}');
        } else if (v instanceof Iterable<?> it) {
            sb.append('[');
            boolean first = true;
            for (Object o : it) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                write(sb, o, depth + 1);
            }
            sb.append(']');
        } else if (v instanceof Double d) {
            // NaN / Infinity 直接 append 会写出 NaN / Infinity，那是非法 JSON，面板整帧解析失败
            sb.append(Double.isFinite(d) ? d.toString() : "null");
        } else if (v instanceof Float f) {
            sb.append(Float.isFinite(f) ? f.toString() : "null");
        } else if (v instanceof Number || v instanceof Boolean) {
            sb.append(v);
        } else {
            writeString(sb, String.valueOf(v));
        }
    }

    private static void writeString(StringBuilder sb, String s) {
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '\t' -> sb.append("\\t");
                case '\n' -> sb.append("\\n");
                case '\r' -> sb.append("\\r");
                case '"' -> sb.append("\\\"");
                case '\\' -> sb.append("\\\\");
                default -> {
                    if (c < ' ') {
                        sb.append(String.format("\\u%04x", Integer.valueOf(c)));
                    } else {
                        sb.append(c);
                    }
                }
            }
        }
        sb.append('"');
    }

    // ------------------------------------------------------------------
    // 解码
    // ------------------------------------------------------------------

    /** 顶层必须是对象；任何解析问题都返回 null，由调用方决定怎么记日志。 */
    static Map<String, Object> decodeObject(String text) {
        if (text == null) {
            return null;
        }
        try {
            Parser p = new Parser(text);
            Object v = p.parseValue();
            p.skipWs();
            if (!(v instanceof Map<?, ?> raw)) {
                return null;
            }
            Map<String, Object> out = new LinkedHashMap<>();
            for (Entry<?, ?> e : raw.entrySet()) {
                out.put(String.valueOf(e.getKey()), e.getValue());
            }
            return out;
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static final class Parser {
        private final String s;
        private int i;
        private int depth;

        Parser(String s) {
            this.s = s;
        }

        Object parseValue() {
            skipWs();
            if (i >= s.length()) {
                throw new IllegalArgumentException("空输入");
            }
            char c = s.charAt(i);
            return switch (c) {
                case '"' -> parseString();
                case '[' -> parseArray();
                case 'f' -> parseLiteral("false", Boolean.FALSE);
                case 'n' -> parseLiteral("null", null);
                case 't' -> parseLiteral("true", Boolean.TRUE);
                case '{' -> parseObject();
                default -> parseNumber();
            };
        }

        private void enter() {
            if (++depth > MAX_DEPTH) {
                throw new IllegalArgumentException("嵌套超过 " + MAX_DEPTH + " 层");
            }
        }

        Map<String, Object> parseObject() {
            expect('{');
            enter();
            try {
                Map<String, Object> map = new LinkedHashMap<>();
                skipWs();
                if (peek() == '}') {
                    i++;
                    return map;
                }
                char c;
                do {
                    skipWs();
                    String key = parseString();
                    skipWs();
                    expect(':');
                    map.put(key, parseValue());
                    skipWs();
                    c = next();
                    if (c == '}') {
                        return map;
                    }
                } while (c == ',');
                throw new IllegalArgumentException("对象里期待 , 或 }，遇到 " + c);
            } finally {
                depth--;
            }
        }

        List<Object> parseArray() {
            expect('[');
            enter();
            try {
                List<Object> list = new ArrayList<>();
                skipWs();
                if (peek() == ']') {
                    i++;
                    return list;
                }
                char c;
                do {
                    list.add(parseValue());
                    skipWs();
                    c = next();
                    if (c == ']') {
                        return list;
                    }
                } while (c == ',');
                throw new IllegalArgumentException("数组里期待 , 或 ]，遇到 " + c);
            } finally {
                depth--;
            }
        }

        String parseString() {
            expect('"');
            StringBuilder sb = new StringBuilder();
            while (true) {
                char c = next();
                if (c == '"') {
                    return sb.toString();
                }
                if (c != '\\') {
                    sb.append(c);
                    continue;
                }
                char esc = next();
                switch (esc) {
                    case '"' -> sb.append('"');
                    case '/' -> sb.append('/');
                    case '\\' -> sb.append('\\');
                    case 'b' -> sb.append('\b');
                    case 'f' -> sb.append('\f');
                    case 'n' -> sb.append('\n');
                    case 'r' -> sb.append('\r');
                    case 't' -> sb.append('\t');
                    case 'u' -> {
                        if (i + 4 > s.length()) {
                            throw new IllegalArgumentException("\\u 转义不完整");
                        }
                        sb.append((char) Integer.parseInt(s.substring(i, i + 4), 16));
                        i += 4;
                    }
                    default -> throw new IllegalArgumentException("未知转义 \\" + esc);
                }
            }
        }

        Object parseNumber() {
            int start = i;
            while (i < s.length()) {
                char c = s.charAt(i);
                if (c != '-' && c != '+' && c != '.' && c != 'e' && c != 'E' && (c < '0' || c > '9')) {
                    break;
                }
                i++;
            }
            String num = s.substring(start, i);
            if (num.isEmpty()) {
                throw new IllegalArgumentException("不是数字，位置 " + start);
            }
            if (!num.contains(".") && !num.contains("e") && !num.contains("E")) {
                long asLong = Long.parseLong(num);
                if (asLong >= Integer.MIN_VALUE && asLong <= Integer.MAX_VALUE) {
                    return (int) asLong;
                }
                return asLong;
            }
            return Double.parseDouble(num);
        }

        Object parseLiteral(String literal, Object value) {
            if (!s.startsWith(literal, i)) {
                throw new IllegalArgumentException("期待 " + literal + "，位置 " + i);
            }
            i += literal.length();
            return value;
        }

        void skipWs() {
            while (i < s.length() && Character.isWhitespace(s.charAt(i))) {
                i++;
            }
        }

        char peek() {
            if (i >= s.length()) {
                throw new IllegalArgumentException("输入意外结束");
            }
            return s.charAt(i);
        }

        char next() {
            char c = peek();
            i++;
            return c;
        }

        void expect(char c) {
            if (next() != c) {
                throw new IllegalArgumentException("期待 " + c + "，位置 " + (i - 1));
            }
        }
    }
}
