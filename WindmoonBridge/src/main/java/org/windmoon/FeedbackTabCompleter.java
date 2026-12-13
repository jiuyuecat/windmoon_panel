package org.windmoon;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.command.TabCompleter;
import org.bukkit.util.StringUtil;

public class FeedbackTabCompleter implements TabCompleter {
    private final WindmoonBridge plugin;

    public FeedbackTabCompleter(WindmoonBridge plugin) {
        this.plugin = plugin;
    }

    @Override
    public List<String> onTabComplete(CommandSender sender, Command cmd, String label, String[] args) {
        if (!cmd.getName().equalsIgnoreCase("wm")) {
            return Collections.emptyList();
        }
        if (args.length == 1) {
            List<String> opts = new ArrayList<>();
            opts.add("feedback");
            opts.add("bind");
            if (sender.hasPermission("windmoonticket.admin")) {
                opts.add("test");
                opts.add("reload");
            }
            return StringUtil.copyPartialMatches(args[0], opts, new ArrayList<>());
        }
        if (args.length == 2 && "feedback".equalsIgnoreCase(args[0])) {
            List<String> opts = new ArrayList<>();
            opts.add(sender.getName());
            opts.add("<QQ号>");
            return StringUtil.copyPartialMatches(args[1], opts, new ArrayList<>());
        }
        if (args.length == 3 && "feedback".equalsIgnoreCase(args[0])) {
            return StringUtil.copyPartialMatches(args[2], plugin.panelServers(), new ArrayList<>());
        }
        return Collections.emptyList();
    }
}
