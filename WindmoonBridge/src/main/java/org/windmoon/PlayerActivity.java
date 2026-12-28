package org.windmoon;

import io.papermc.paper.threadedregions.scheduler.ScheduledTask;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import org.bukkit.Bukkit;
import org.bukkit.entity.Player;

final class PlayerActivity {
    static final long AFK_THRESHOLD_SECONDS = 180L;
    private static final long SAMPLE_SECONDS = 5L;

    private final WindmoonBridge plugin;
    private final Map<UUID, Entry> entries = new ConcurrentHashMap<>();
    private volatile ScheduledTask task;

    PlayerActivity(WindmoonBridge plugin) {
        this.plugin = plugin;
    }

    void start() {
        stop();
        task = Schedulers.asyncTimer(plugin, this::sampleAll, SAMPLE_SECONDS, SAMPLE_SECONDS);
    }

    void stop() {
        Schedulers.cancel(task);
        task = null;
        entries.clear();
    }

    void begin(UUID uuid) {
        if (uuid != null) {
            Entry e = new Entry();
            e.lastSample = now();
            entries.put(uuid, e);
        }
    }

    Map<String, Object> finish(UUID uuid) {
        Map<String, Object> out = new LinkedHashMap<>();
        Entry e = uuid == null ? null : entries.remove(uuid);
        out.put("afk", e == null ? 0L : e.afkSeconds);
        if (e != null && e.pingCount != 0) {
            out.put("ping_min", e.pingMin);
            out.put("ping_avg", (int) Math.round((double) e.pingSum / e.pingCount));
            out.put("ping_max", e.pingMax);
        } else {
            out.put("ping_min", null);
            out.put("ping_avg", null);
            out.put("ping_max", null);
        }
        return out;
    }

    void sampleNow(Player player) {
        if (player != null) {
            Entry e = entries.computeIfAbsent(player.getUniqueId(), k -> new Entry());
            sample(player, e, now());
        }
    }

    private void sampleAll() {
        // 异步线程直接遍历 getOnlinePlayers() 会撞上并发的进退服（CME），一旦抛出整个周期任务就停了。
        // 先在全局区域线程上取快照，再逐个投到玩家自己的线程采样。
        Schedulers.global(plugin, () -> {
            long now = now();
            for (Player p : StatusPayload.onlinePlayers()) {
                Entry e = entries.computeIfAbsent(p.getUniqueId(), k -> new Entry());
                Schedulers.forPlayer(plugin, p, () -> sample(p, e, now));
            }
        });
    }

    private void sample(Player p, Entry e, long now) {
        try {
            Duration idle = p.getIdleDuration();
            long idleSeconds = idle == null ? 0L : idle.getSeconds();
            if (idleSeconds >= AFK_THRESHOLD_SECONDS) {
                long delta = now - e.lastSample;
                if (delta > 0L) {
                    e.afkSeconds = e.afkSeconds + Math.min(delta, 10L);
                }
            }
            e.lastSample = now;
        } catch (Throwable ignored) {
        }

        try {
            int ping = p.getPing();
            if (ping >= 0) {
                if (ping < e.pingMin) {
                    e.pingMin = ping;
                }
                if (ping > e.pingMax) {
                    e.pingMax = ping;
                }
                e.pingSum += ping;
                e.pingCount++;
            }
        } catch (Throwable ignored) {
        }
    }

    private static long now() {
        return System.currentTimeMillis() / 1000L;
    }

    private static final class Entry {
        volatile long afkSeconds;
        volatile long lastSample;
        volatile int pingMin = Integer.MAX_VALUE;
        volatile int pingMax;
        volatile long pingSum;
        volatile int pingCount;
    }
}
