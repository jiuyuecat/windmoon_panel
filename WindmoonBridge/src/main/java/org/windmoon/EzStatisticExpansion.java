package org.windmoon;

import java.util.regex.Matcher;
import java.util.regex.Pattern;
import me.clip.placeholderapi.expansion.PlaceholderExpansion;
import org.bukkit.Material;
import org.bukkit.OfflinePlayer;
import org.bukkit.Statistic;
import org.bukkit.entity.EntityType;

/**
 * 独立注册的 PlaceholderAPI 扩展，提供 {@code %ez-statistic_*} 统计占位符。
 *
 * <p>解析算法照抄 EasyBot 的 OfflineStatisticExpansion，但本插件不依赖 EasyBot：
 * 没装 EasyBot 的服务器由我们提供这些变量；若服务器上已有同名扩展（例如真装了
 * EasyBot），由 {@link WindmoonBridge#onEnable()} 跳过注册，避免覆盖或冲突。
 *
 * <p><b>线程说明</b>：PAPI 的 {@link #onRequest(OfflinePlayer, String)} 是同步接口，离线玩家的
 * {@code getStatistic} 可能从磁盘读 NBT，不能由区域线程直接调 —— 桥收到带离线玩家上下文的
 * 变量查询时，由 {@link BridgeActions} 先挪到异步线程再调进来。
 */
public final class EzStatisticExpansion extends PlaceholderExpansion {

    // 与 EasyBot 的 StatisticsParser 一致：取参数里的统计枚举名（忽略大小写匹配），
    // 后面的 $i= / $e= 等附加参数由下面两条正则单独解析。
    private static final Pattern STAT_NAME =
            Pattern.compile("^(\\w+)(?:\\$[^&=]+=[^&]+)*$", Pattern.CASE_INSENSITIVE);
    private static final Pattern ITEM_PARAM = Pattern.compile("(?i)\\$i=([^$&]+)");
    private static final Pattern ENTITY_PARAM = Pattern.compile("(?i)\\$e=([^$&]+)");

    private final WindmoonBridge plugin;

    public EzStatisticExpansion(WindmoonBridge plugin) {
        this.plugin = plugin;
    }

    @Override
    public String getIdentifier() {
        return "ez-statistic";
    }

    @Override
    public String getAuthor() {
        return "jiuyuecat";
    }

    @Override
    public String getVersion() {
        try {
            String v = plugin.getPluginMeta().getVersion();
            return v == null || v.isBlank() ? "1.0.0" : v;
        } catch (Throwable t) {
            return "1.0.0";
        }
    }

    @Override
    public boolean canRegister() {
        return true;
    }

    /**
     * 用 onRequest（而不是 onPlaceholderRequest）解析，这样离线玩家也能取统计值。
     *
     * @return 统计值字符串；参数不合法、枚举名不存在或读取失败时返回 null（不抛异常炸掉 PAPI）
     */
    @Override
    public String onRequest(OfflinePlayer player, String params) {
        if (player == null || params == null || params.isEmpty()) {
            return null;
        }
        try {
            Matcher statMatcher = STAT_NAME.matcher(params);
            if (!statMatcher.matches()) {
                return null;
            }
            // Statistic 枚举名区分大小写，这里照抄 EasyBot：不做大小写转换，必须是枚举原名。
            Statistic stat = Statistic.valueOf(statMatcher.group(1));

            String item = extract(ITEM_PARAM, params);
            if (item != null) {
                return String.valueOf(player.getStatistic(stat, Material.valueOf(item)));
            }

            String entity = extract(ENTITY_PARAM, params);
            if (entity != null) {
                return String.valueOf(player.getStatistic(stat, EntityType.valueOf(entity)));
            }

            return String.valueOf(player.getStatistic(stat));
        } catch (Throwable t) {
            // Material/EntityType/Statistic.valueOf 或 getStatistic 都可能抛异常，
            // 统一吞掉返回 null —— 解析失败不能影响 PAPI 对其它占位符的处理。
            return null;
        }
    }

    private static String extract(Pattern pattern, String params) {
        Matcher matcher = pattern.matcher(params);
        return matcher.find() ? matcher.group(1) : null;
    }
}
