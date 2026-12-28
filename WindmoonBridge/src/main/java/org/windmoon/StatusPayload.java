package org.windmoon;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.InputStream;
import java.lang.management.ManagementFactory;
import java.lang.management.OperatingSystemMXBean;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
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

/**
 * 状态帧用到的各种读数。
 *
 * <p>分两类：<b>要在全局区域线程上读的</b>（遍历在线玩家、读服务端状态）集中在 {@link #snapshot()} /
 * {@link #serverInfo}，调用方必须先把任务投到调度器上再调；其余（CPU、内存、磁盘、温度、档案）在哪个线程都行，
 * 但温度可能要拉 PowerShell，所以放异步线程做。
 */
final class StatusPayload {
    /** CPU 温度成功读数的缓存时间 */
    private static final long CPU_TEMP_TTL_MS = 30000L;
    /** CPU 温度读不到时的负缓存：Windows 上一次失败要连拉两个 PowerShell，不能每 30 秒来一遍 */
    private static final long CPU_TEMP_NEGATIVE_TTL_MS = TimeUnit.MINUTES.toMillis(5L);
    private static final Object CPU_TEMP_LOCK = new Object();
    private static volatile double cpuTempValue = -1.0;
    private static volatile long cpuTempAt = 0L;
    /** CPU 型号一个进程内不会变：null = 还没读过，空串 = 读不到 */
    private static volatile String cpuName;

    private StatusPayload() {
    }

    /**
     * 必须在全局区域线程上读的那部分读数。异步线程（状态上报、动作处理）只拿这份快照，不直接去遍历在线玩家。
     */
    record Snapshot(List<String> players, int online, int max, String motd, String core, String version,
                    double tps, double[] mspt, int[] ping) {
    }

    /** 在全局区域线程上调用。任何一项读不到都给「没这项」的值（-1 / null / 空），不抛异常。 */
    static Snapshot snapshot() {
        List<Player> players = onlinePlayers();
        List<String> names = new ArrayList<>(players.size());
        for (Player p : players) {
            names.add(safe(p::getName));
        }
        int max;
        try {
            max = Bukkit.getMaxPlayers();
        } catch (Throwable e) {
            max = 0;
        }
        return new Snapshot(List.copyOf(names), players.size(), max, motd(), safe(Bukkit::getName),
                safe(Bukkit::getVersion), tps(), mspt(), ping(players));
    }

    /**
     * 全局区域线程上取一份在线玩家快照。
     * 遍历在线玩家视图时撞上并发进退服会抛 ConcurrentModificationException —— 那会把周期任务整个带停，
     * 所以这里抓掉，拿到多少算多少。
     */
    static List<Player> onlinePlayers() {
        List<Player> out = new ArrayList<>();
        try {
            for (Player p : Bukkit.getOnlinePlayers()) {
                if (p != null) {
                    out.add(p);
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    /** GET_SERVER_INFO 的回帧。全局区域线程上调用（要数在线玩家）。 */
    static Map<String, Object> serverInfo(WindmoonBridge plugin) {
        Map<String, Object> data = new LinkedHashMap<>();
        data.put("success", true);
        data.put("name", plugin.serverName());
        data.put("version", safe(Bukkit::getVersion));
        data.put("bukkit_version", safe(Bukkit::getBukkitVersion));
        data.put("online", onlinePlayers().size());
        data.put("max", Bukkit.getMaxPlayers());
        // 面板的实时读数解析要求 tps / memory_used / max_memory 三项齐全，
        // 缺一即整份判不可用（见面板 protocol.py 的 server_info_readings）。
        // TPS 取不到时按协议明确给 null，不塞 -1 之类的哨兵值。
        double tps = tps();
        data.put("tps", tps >= 0 ? tps : null);
        data.put("memory_used", ramUsedMb());
        data.put("max_memory", ramMaxMb());
        data.put("papi", plugin.hasPlaceholderApi());
        data.put("plugin_version", plugin.getPluginMeta().getVersion());
        return data;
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
        // cpu_name 以前填的是 os.arch（amd64 之类），面板「硬件档案」显示出来没有信息量。读不到真实型号就不写这个键（面板对缺失键不显示）。
        String model = cpuName();
        if (!model.isEmpty()) {
            m.put("cpu_name", model);
        }
        m.put("cpu_count", rt.availableProcessors());
        m.put("cpu_use", cpu());
        return m;
    }

    /** 真实 CPU 型号：Windows 读环境变量 PROCESSOR_IDENTIFIER，Linux 读 /proc/cpuinfo 的 model name；读不到返回空串 */
    private static String cpuName() {
        String name = cpuName;
        if (name != null) {
            return name;
        }
        name = readCpuName();
        cpuName = name;
        return name;
    }

    private static String readCpuName() {
        try {
            String os = System.getProperty("os.name", "").toLowerCase(Locale.ROOT);
            if (os.contains("win")) {
                String id = System.getenv("PROCESSOR_IDENTIFIER");
                return id == null ? "" : id.trim();
            }
            if (os.contains("linux")) {
                try (BufferedReader reader = Files.newBufferedReader(Path.of("/proc/cpuinfo"), StandardCharsets.UTF_8)) {
                    String line;
                    while ((line = reader.readLine()) != null) {
                        int idx = line.indexOf("model name");
                        if (idx < 0) {
                            continue;
                        }
                        int colon = line.indexOf(':', idx);
                        String value = colon < 0 ? "" : line.substring(colon + 1).trim();
                        if (!value.isEmpty()) {
                            return value;
                        }
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return "";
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
        if (cpuTempFresh(now)) {
            return cpuTempValue;
        }

        synchronized (CPU_TEMP_LOCK) {
            now = System.currentTimeMillis();
            if (cpuTempFresh(now)) {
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

    /** 成功读数缓存 30 秒；读不到按负缓存 5 分钟 —— Windows 上一次失败要连拉两个 PowerShell（各带 2 秒看门狗） */
    private static boolean cpuTempFresh(long now) {
        if (cpuTempAt == 0L) {
            return false;
        }
        long ttl = cpuTempValue >= 0.0 ? CPU_TEMP_TTL_MS : CPU_TEMP_NEGATIVE_TTL_MS;
        return now - cpuTempAt < ttl;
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

    /** @param players 全局区域线程上取好的在线玩家快照 */
    static int[] ping(List<Player> players) {
        if (players.isEmpty()) {
            return null;
        }

        int min = Integer.MAX_VALUE;
        int max = 0;
        long sum = 0L;
        int count = 0;
        for (Player p : players) {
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

    /** 全插件唯一的 safe()：读不到就给空串，绝不抛 */
    static String safe(Supplier<String> supplier) {
        try {
            String v = supplier.get();
            return v == null ? "" : v;
        } catch (Throwable e) {
            return "";
        }
    }
}
