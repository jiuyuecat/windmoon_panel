package org.windmoon;

import java.io.File;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.util.ArrayList;
import java.util.List;
import java.util.logging.Level;
import org.bukkit.configuration.file.YamlConfiguration;
import org.bukkit.plugin.java.JavaPlugin;

final class ConfigUpdater {
    private ConfigUpdater() {
    }

    static void apply(JavaPlugin plugin) {
        File file = new File(plugin.getDataFolder(), "config.yml");
        if (!file.isFile()) {
            return;
        }

        YamlConfiguration current = new YamlConfiguration();
        try {
            current.load(file);
        } catch (Exception e) {
            plugin.getLogger().log(Level.WARNING, "现有 config.yml 读取失败，跳过自动升级（文件未改动）", e);
            return;
        }

        YamlConfiguration defaults;
        try (InputStream in = plugin.getResource("config.yml")) {
            if (in == null) {
                plugin.getLogger().warning("jar 内缺少 config.yml，跳过配置升级");
                return;
            }
            defaults = YamlConfiguration.loadConfiguration(new InputStreamReader(in, StandardCharsets.UTF_8));
        } catch (Exception e) {
            plugin.getLogger().log(Level.WARNING, "读取内置 config.yml 失败，跳过配置升级", e);
            return;
        }

        List<String> added = merge(current, defaults);
        if (!added.isEmpty()) {
            try {
                Files.copy(file.toPath(), new File(plugin.getDataFolder(), "config.yml.bak").toPath(),
                        StandardCopyOption.REPLACE_EXISTING);
                current.save(file);
                // 别指望后面某次 getConfig() 懒加载恰好读到刚写的文件，这里立即重载，让本次 onEnable 的其余逻辑读到补齐后的配置
                plugin.reloadConfig();
                plugin.getLogger().info("config.yml 已自动补齐 " + added.size() + " 项："
                        + String.join(", ", added) + "（原文件备份为 config.yml.bak）");
            } catch (Exception e) {
                plugin.getLogger().log(Level.SEVERE, "config.yml 自动升级失败，请检查 config.yml.bak", e);
            }
        }
    }

    static List<String> merge(YamlConfiguration current, YamlConfiguration defaults) {
        List<String> added = new ArrayList<>();
        for (String key : defaults.getKeys(true)) {
            if (!defaults.isConfigurationSection(key) && !current.contains(key)) {
                current.set(key, defaults.get(key));
                List<String> comments = defaults.getComments(key);
                if (!comments.isEmpty()) {
                    current.setComments(key, comments);
                }
                added.add(key);
            }
        }
        return added;
    }
}
