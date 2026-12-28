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

    /**
     * 把任务投到玩家自己所属的线程上（Paper 是主线程，Folia 是该玩家所在区域的线程）。
     *
     * @return 是否投递成功。玩家已经退服 / 实体已被回收时 {@link io.papermc.paper.threadedregions.scheduler.EntityScheduler#run}
     *         返回 null 且不会执行任务 —— 调用方必须据此回「不在线」之类的失败，不能当成已经做了。
     */
    static boolean forPlayer(Plugin plugin, Player player, Runnable body) {
        return player.getScheduler().run(plugin, task -> body.run(), NOOP) != null;
    }

    static void cancel(ScheduledTask task) {
        if (task != null) {
            task.cancel();
        }
    }
}
