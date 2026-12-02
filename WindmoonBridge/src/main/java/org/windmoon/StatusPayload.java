package org.windmoon;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.InputStream;
import java.lang.management.ManagementFactory;
import java.lang.management.OperatingSystemMXBean;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;
import net.kyori.adventure.text.serializer.plain.PlainTextComponentSerializer;
import org.bukkit.Bukkit;
import org.bukkit.entity.Player;
import org.bukkit.plugin.Plugin;

final class StatusPayload {
    private static final long CPU_TEMP_TTL_MS = 30000L;
    private static final Object CPU_TEMP_LOCK = new Object();
    private static volatile double cpuTempValue = -1.0;
    private static volatile long cpuTempAt = 0L;

    private StatusPayload() {
    }

    static Map<String, Object> profile(WindmoonBridge plugin) {
        Runtime rt = Runtime.getRuntime();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("os_name", safe(() -> System.getProperty("os.name") + " " + System.getProperty("os.version")));
        m.put("jvm", safe(() -> System.getProperty("java.vm.name")));
        m.put("java_version", safe(() -> System.getProperty("java.version")));
        m.put("user_name", safe(() -> System.getProperty("user.name")));
        m.put("plugin_version", safe(() -> plugin.getPluginMeta().getVersion()));
        m.put("max_memory", rt.maxMemory() / 1024L / 1024L);
        m.put("memory_used", ramUsedMb());
        m.put("memory_free", rt.freeMemory() / 1024L / 1024L);
        m.put("memory_total", rt.totalMemory() / 1024L / 1024L);
        m.put("cpu_name", safe(() -> System.getProperty("os.arch")));
        m.put("cpu_count", rt.availableProcessors());
        m.put("cpu_use", cpu());
        return m;
    }

    static double cpu() {
        Object bean = ManagementFactory.getOperatingSystemMXBean();
        Double load = invokeLoad(bean, "com.sun.management.OperatingSystemMXBean", "getProcessCpuLoad");
        if (load == null) {
            load = invokeLoad(bean, "com.sun.management.OperatingSystemMXBean", "getCpuLoad");
        }
        if (load != null && load >= 0.0) {
            return round(load * 100.0, 1);
        }

        try {
            OperatingSystemMXBean os = ManagementFactory.getOperatingSystemMXBean();
            double avg = os.getSystemLoadAverage();
            int cores = Math.max(1, os.getAvailableProcessors());
            if (avg >= 0.0) {
                return round(Math.min(100.0, avg / cores * 100.0), 1);
            }
        } catch (Throwable ignored) {
        }
        return -1.0;
    }

    private static Double invokeLoad(Object bean, String interfaceName, String method) {
        if (bean == null) {
            return null;
        }
        try {
            Class<?> iface = Class.forName(interfaceName);
            Method m = iface.getMethod(method);
            Object v = m.invoke(bean);
            return v instanceof Number ? ((Number) v).doubleValue() : null;
        } catch (Throwable e) {
            return null;
        }
    }

    static long ramUsedMb() {
        Runtime rt = Runtime.getRuntime();
        return (rt.totalMemory() - rt.freeMemory()) / 1048576L;
    }

    static long ramMaxMb() {
        return Runtime.getRuntime().maxMemory() / 1048576L;
    }

    static long diskFreeMb() {
        try {
            File dir = Bukkit.getWorldContainer();
            if (dir == null) {
                dir = new File(".");
            }
            long bytes = dir.getUsableSpace();
            return bytes > 0L ? bytes / 1048576L : -1L;
        } catch (Throwable e) {
            return -1L;
        }
    }

    static long uptimeSeconds() {
        try {
            return ManagementFactory.getRuntimeMXBean().getUptime() / 1000L;
        } catch (Throwable e) {
            return -1L;
        }
    }

    static double cpuTemp() {
        long now = System.currentTimeMillis();
        if (cpuTempAt != 0L && now - cpuTempAt < CPU_TEMP_TTL_MS) {
            return cpuTempValue;
        }

        synchronized (CPU_TEMP_LOCK) {
            now = System.currentTimeMillis();
            if (cpuTempAt != 0L && now - cpuTempAt < CPU_TEMP_TTL_MS) {
                return cpuTempValue;
            }
            double value;
            try {
                value = readCpuTemp();
            } catch (Throwable e) {
                value = -1.0;
            }
            cpuTempValue = value;
            cpuTempAt = now;
            return value;
        }
    }

    private static double readCpuTemp() {
        String os = System.getProperty("os.name", "").toLowerCase(Locale.ROOT);
        if (os.contains("win")) {
            return windowsCpuTemp();
        }
        return os.contains("linux") ? linuxCpuTemp() : -1.0;
    }

    private static double linuxCpuTemp() {
        File[] zones = new File("/sys/class/thermal").listFiles(f -> f.isDirectory() && f.getName().startsWith("thermal_zone"));
        if (zones == null) {
            return -1.0;
        }

        List<String> temps = new ArrayList<>();
        List<String> types = new ArrayList<>();
        for (File zone : zones) {
            temps.add(readFirstLine(new File(zone, "temp")));
            types.add(readFirstLine(new File(zone, "type")));
        }
        return pickZone(temps, types);
    }

    static double pickZone(List<String> temps, List<String> types) {
        double cpuZone = -1.0;
        double anyZone = -1.0;
        for (int i = 0; i < temps.size(); i++) {
            double temp = parseSysfs(temps.get(i));
            if (temp < 0.0) {
                continue;
            }
            anyZone = Math.max(anyZone, temp);
            String type = types != null && i < types.size() && types.get(i) != null
                    ? types.get(i).toLowerCase(Locale.ROOT) : "";
            if (type.contains("x86_pkg_temp") || type.contains("cpu") || type.contains("coretemp")) {
                cpuZone = Math.max(cpuZone, temp);
            }
        }
        return cpuZone >= 0.0 ? cpuZone : anyZone;
    }

    static double parseSysfs(String raw) {
        double milli = parsePositive(raw);
        if (milli < 0.0) {
            return -1.0;
        }
        double celsius = milli / 1000.0;
        return validTemp(celsius) ? round(celsius, 1) : -1.0;
    }

    private static double windowsCpuTemp() {
        double value = runWmiQuery(
                "Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction SilentlyContinue | ForEach-Object { if ($_.HighPrecisionTemperature) { $_.HighPrecisionTemperature } else { $_.Temperature * 10 } }",
                10.0);
        return value >= 0.0
                ? value
                : runWmiQuery("(Get-CimInstance -Namespace root/WMI -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop).CurrentTemperature", 10.0);
    }

    private static double runWmiQuery(String script, double divisor) {
        ProcessBuilder pb = new ProcessBuilder("powershell", "-NoProfile", "-Command", script);
        pb.redirectErrorStream(true);
        Process process = null;
        AtomicBoolean timedOut = new AtomicBoolean(false);

        try {
            Process started = pb.start();
            process = started;
            Thread watchdog = new Thread(() -> {
                try {
                    if (!started.waitFor(2L, TimeUnit.SECONDS)) {
                        timedOut.set(true);
                        started.destroyForcibly();
                    }
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }, "WindmoonBridge-cpu-temp-timeout");
            watchdog.setDaemon(true);
            watchdog.start();

            String output;
            try (InputStream in = process.getInputStream()) {
                output = new String(in.readAllBytes(), StandardCharsets.UTF_8);
            }

            watchdog.interrupt();
            process.waitFor();
            return timedOut.get() ? -1.0 : parseWindowsOutput(output, divisor);
        } catch (Throwable e) {
            return -1.0;
        } finally {
            if (process != null && process.isAlive()) {
                process.destroyForcibly();
            }
        }
    }

    static double parseWindowsOutput(String output, double divisor) {
        if (output == null) {
            return -1.0;
        }
        if (!(divisor > 0.0)) {
            divisor = 10.0;
        }

        double best = -1.0;
        for (String line : output.split("\\R")) {
            double raw = parsePositive(line);
            if (raw < 0.0) {
                continue;
            }
            double celsius = raw / divisor - 273.15;
            if (validTemp(celsius)) {
                best = Math.max(best, celsius);
            }
        }
        return best < 0.0 ? -1.0 : round(best, 1);
    }

    private static boolean validTemp(double celsius) {
        return celsius > 0.0 && celsius <= 150.0;
    }

    private static double parsePositive(String raw) {
        if (raw == null) {
            return -1.0;
        }
        String s = raw.trim();
        if (s.isEmpty()) {
            return -1.0;
        }
        try {
            double v = Double.parseDouble(s);
            return v > 0.0 ? v : -1.0;
        } catch (NumberFormatException e) {
            return -1.0;
        }
    }

    private static String readFirstLine(File file) {
        try (BufferedReader reader = new BufferedReader(new FileReader(file, StandardCharsets.UTF_8))) {
            String line = reader.readLine();
            return line == null ? "" : line;
        } catch (Throwable e) {
            return "";
        }
    }

    static String motd() {
        try {
            return PlainTextComponentSerializer.plainText().serialize(Bukkit.getServer().motd());
        } catch (Throwable e) {
            return "";
        }
    }

    static double tps() {
        try {
            double[] tps = Bukkit.getTPS();
            if (tps != null && tps.length > 0) {
                return Math.round(tps[0] * 100.0) / 100.0;
            }
        } catch (Throwable ignored) {
        }
        return -1.0;
    }

    static double[] mspt() {
        double[] out = new double[]{-1.0, -1.0, -1.0};
        long[] tickTimes = null;
        try {
            tickTimes = Bukkit.getServer().getTickTimes();
        } catch (Throwable ignored) {
        }

        if (tickTimes != null && tickTimes.length > 0) {
            double[] ms = new double[tickTimes.length];
            double sum = 0.0;
            for (int i = 0; i < tickTimes.length; i++) {
                ms[i] = tickTimes[i] / 1000000.0;
                sum += ms[i];
            }
            double avg = sum / ms.length;
            double[] sorted = ms.clone();
            Arrays.sort(sorted);
            int idx = Math.max(0, Math.min(sorted.length - 1, (int) Math.round(0.95 * (sorted.length - 1))));
            double p95 = sorted[idx];
            double var = 0.0;
            for (double v : ms) {
                double d = v - avg;
                var += d * d;
            }
            out[0] = round(avg, 2);
            out[1] = round(p95, 2);
            out[2] = round(Math.sqrt(var / ms.length), 2);
            return out;
        }

        try {
            double avg = Bukkit.getServer().getAverageTickTime();
            if (avg > 0.0) {
                out[0] = round(avg, 2);
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    static int[] ping() {
        List<Player> online = new ArrayList<>(Bukkit.getOnlinePlayers());
        if (online.isEmpty()) {
            return null;
        }

        int min = Integer.MAX_VALUE;
        int max = 0;
        long sum = 0L;
        int count = 0;
        for (Player p : online) {
            try {
                int v = p.getPing();
                if (v >= 0) {
                    if (v < min) {
                        min = v;
                    }
                    if (v > max) {
                        max = v;
                    }
                    sum += v;
                    count++;
                }
            } catch (Throwable ignored) {
            }
        }
        return count == 0 ? null : new int[]{min, (int) Math.round((double) sum / count), max};
    }

    static List<Map<String, Object>> pluginList() {
        List<Map<String, Object>> out = new ArrayList<>();
        try {
            for (Plugin p : Bukkit.getPluginManager().getPlugins()) {
                if (p != null) {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("name", safe(p::getName));
                    m.put("version", pluginVersion(p));
                    m.put("enabled", p.isEnabled());
                    out.add(m);
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    private static String pluginVersion(Plugin p) {
        try {
            String v = p.getPluginMeta().getVersion();
            if (v != null && !v.isBlank()) {
                return v;
            }
        } catch (Throwable ignored) {
        }

        try {
            String v = p.getDescription().getVersion();
            return v == null ? "" : v;
        } catch (Throwable e) {
            return "";
        }
    }

    private static double round(double value, int digits) {
        double scale = Math.pow(10.0, digits);
        return Math.round(value * scale) / scale;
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
