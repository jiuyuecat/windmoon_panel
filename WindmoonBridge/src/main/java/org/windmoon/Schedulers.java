package org.windmoon;

import io.papermc.paper.threadedregions.scheduler.ScheduledTask;
import java.util.concurrent.TimeUnit;
import org.bukkit.Bukkit;
import org.bukkit.entity.Player;
import org.bukkit.plugin.Plugin;

final class Schedulers {
    private static final Runnable NOOP = () -> {
    };

    private Schedulers() {
    }

    static ScheduledTask async(Plugin plugin, Runnable body) {
        return Bukkit.getAsyncScheduler().runNow(plugin, task -> body.run());
    }

    static ScheduledTask asyncTimer(Plugin plugin, Runnable body, long delaySeconds, long periodSeconds) {
        return Bukkit.getAsyncScheduler().runAtFixedRate(
                plugin, task -> body.run(), Math.max(1L, delaySeconds), Math.max(1L, periodSeconds), TimeUnit.SECONDS);
    }

    static ScheduledTask asyncLater(Plugin plugin, Runnable body, long delaySeconds) {
        return Bukkit.getAsyncScheduler().runDelayed(
                plugin, task -> body.run(), Math.max(1L, delaySeconds), TimeUnit.SECONDS);
    }

    static void global(Plugin plugin, Runnable body) {
        Bukkit.getGlobalRegionScheduler().execute(plugin, body);
    }

    static void forPlayer(Plugin plugin, Player player, Runnable body) {
        player.getScheduler().run(plugin, task -> body.run(), NOOP);
    }

    static void cancel(ScheduledTask task) {
        if (task != null) {
            task.cancel();
        }
    }
}
