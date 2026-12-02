package org.windmoon;

import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.serializer.legacy.LegacyComponentSerializer;

final class LegacyText {
    private static final String CODES = "0123456789abcdefklmnorABCDEFKLMNOR";
    private static final LegacyComponentSerializer LEGACY = LegacyComponentSerializer.legacySection();

    private LegacyText() {
    }

    static Component parse(String text) {
        String colored = colorize(text);
        try {
            return LEGACY.deserialize(colored);
        } catch (Throwable e) {
            return Component.text(colored);
        }
    }

    static String colorize(String text) {
        if (text != null && text.indexOf('&') >= 0) {
            char[] chars = text.toCharArray();
            for (int i = 0; i + 1 < chars.length; i++) {
                if (chars[i] == '&' && CODES.indexOf(chars[i + 1]) >= 0) {
                    chars[i] = '§';
                    chars[i + 1] = Character.toLowerCase(chars[i + 1]);
                }
            }
            return new String(chars);
        }
        return text == null ? "" : text;
    }
}
