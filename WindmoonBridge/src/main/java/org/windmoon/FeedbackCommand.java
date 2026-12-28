package org.windmoon;

import java.util.LinkedHashMap;
import java.util.Map;
import org.bukkit.command.Command;
import org.bukkit.command.CommandExecutor;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;

public class FeedbackCommand implements CommandExecutor {
    private final WindmoonBridge plugin;

    public FeedbackCommand(WindmoonBridge plugin) {
        this.plugin = plugin;
    }

    @Override
    public boolean onCommand(CommandSender sender, Command cmd, String label, String[] args) {
        if (args.length == 0) {
            help(sender);
            return true;
        }
        if ("bind".equalsIgnoreCase(args[0]) || "绑定".equals(args[0])) {
            return bind(sender, args);
        }
        if ("test".equalsIgnoreCase(args[0])) {
            return adminTest(sender);
        }
        if ("reload".equalsIgnoreCase(args[0])) {
            return adminReload(sender);
        }
        if (!(sender instanceof Player player)) {
            sender.sendMessage("§c只有玩家可以使用此命令");
            return true;
        }
        if (!sender.hasPermission("windmoonticket.use")) {
            sender.sendMessage("§c你没有权限使用此命令!");
            return true;
        }
        if (!"feedback".equalsIgnoreCase(args[0])) {
            help(sender);
            return true;
        }
        if (!plugin.getConfig().getBoolean("feedback.enabled", true)) {
            player.sendMessage("§c工单功能当前已关闭");
            return true;
        }
        if (args.length < 4) {
            player.sendMessage("§c用法: /wm feedback <ID/QQ> <服务器名> <问题描述>");
            player.sendMessage("§c示例: /wm feedback Player123 生存服 游戏卡顿严重");
            return true;
        }
        if ("<QQ号>".equalsIgnoreCase(args[1])) {
            player.sendMessage("§c你这QQ号挺别致啊,Gun回去!");
            return true;
        }

        StringBuilder issue = new StringBuilder();
        for (int i = 3; i < args.length; i++) {
            if (issue.length() > 0) {
                issue.append(' ');
            }
            issue.append(args[i]);
        }
        submit(player, args[1], args[2], issue.toString());
        return true;
    }

    private boolean bind(CommandSender sender, String[] args) {
        if (!(sender instanceof Player player)) {
            sender.sendMessage("§c这个命令要在游戏里用");
            return true;
        }
        if (args.length < 2 || args[1].isBlank()) {
            player.sendMessage("§e用法: §f/wm bind <验证码>");
            player.sendMessage("§7验证码来自官群：在群里发送 §f绑定 " + player.getName() + " §7即可获取");
            return true;
        }

        BridgeClient client = plugin.bridge();
        if (client == null || !client.isReady()) {
            player.sendMessage("§c面板连接不可用，暂时无法绑定，请稍后再试");
            return true;
        }

        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("op", BridgeProtocol.OP_PACKET);
        frame.put("exec_op", BridgeProtocol.EXEC_CONFIRM_BIND);
        frame.put("player_name", player.getName());
        frame.put("player_uuid", player.getUniqueId().toString());
        frame.put("code", args[1].trim());
        player.sendMessage("§7正在验证…");
        Schedulers.async(plugin, () -> {
            BridgeClient.Reply reply = client.call(frame, Math.max(5, plugin.timeoutSeconds()));
            String text = reply.ok ? reply.str("message", "§a绑定成功") : "§c绑定失败：" + reply.str("message", "面板没有响应");
            Schedulers.forPlayer(plugin, player, () -> player.sendMessage(LegacyText.parse(text)));
        });
        return true;
    }

    private void submit(Player player, String playerId, String server, String issue) {
        BridgeClient client = plugin.bridge();
        if (client == null || !client.isReady()) {
            player.sendMessage("§c暂时连不上面板，稍后再试");
            return;
        }

        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("op", BridgeProtocol.OP_PACKET);
        frame.put("exec_op", BridgeProtocol.EXEC_SUBMIT_TICKET);
        frame.put("player", playerId);
        frame.put("server", server);
        frame.put("issue", issue);
        frame.put("reporter", player.getName());
        frame.put("time", System.currentTimeMillis() / 1000L);
        player.sendMessage("§7正在提交工单...");
        Schedulers.async(plugin, () -> {
            BridgeClient.Reply reply = client.call(frame, Math.max(5, plugin.timeoutSeconds()));
            String text = reply.ok ? reply.str("message", "§a工单已提交，管理团队将尽快处理！")
                    : "§c工单提交失败：" + reply.str("message", "面板没有响应");
            Schedulers.forPlayer(plugin, player, () -> player.sendMessage(LegacyText.parse(text)));
        });
    }

    private boolean adminTest(CommandSender sender) {
        if (!sender.hasPermission("windmoonticket.admin")) {
            sender.sendMessage("§c你没有权限使用此命令!");
            return true;
        }

        BridgeClient client = plugin.bridge();
        if (client == null) {
            sender.sendMessage("§7双向桥未启动（config.yml 里关闭了 bridge.enabled，或 bridge.url / bridge.key 还没填）");
            return true;
        }
        if (client.isReady()) {
            sender.sendMessage("§a双向桥已连接 §7面板识别本服为「" + client.connectedServerName() + "」");
        } else if (client.wasRejected()) {
            // 密钥不对后桥已停止重连；这里清掉拒绝状态重新连一次，好让管理员改完 config.yml 不必重启服务端
            client.reconnect();
            sender.sendMessage("§c双向桥被面板拒绝 —— 密钥不对。已清除拒绝状态重试一次；请到面板「MC 服务器」页"
                    + "重新生成密钥并更新 config.yml 的 bridge.key，再执行 /wm reload");
            return true;
        } else {
            sender.sendMessage("§e双向桥未连接（正在重连）。检查 config.yml 的 bridge.url 能不能从本机访问");
            return true;
        }

        Map<String, Object> frame = new LinkedHashMap<>();
        frame.put("op", BridgeProtocol.OP_PACKET);
        frame.put("exec_op", BridgeProtocol.EXEC_IS_AUTHENTICATED);
        frame.put("player_name", sender instanceof Player p ? p.getName() : "");
        sender.sendMessage("§7正在向面板发一次往返测试…");
        Schedulers.async(plugin, () -> {
            long start = System.currentTimeMillis();
            BridgeClient.Reply reply = client.call(frame, Math.max(5, plugin.timeoutSeconds()));
            long ms = System.currentTimeMillis() - start;
            String text = reply.ok ? "§a面板响应正常 §7（往返 " + ms + " ms）"
                    : "§c面板没有响应：" + reply.str("message", "未知原因");
            replyTo(sender, text);
        });
        return true;
    }

    private boolean adminReload(CommandSender sender) {
        if (!sender.hasPermission("windmoonticket.admin")) {
            sender.sendMessage("§c你没有权限使用此命令!");
            return true;
        }
        plugin.reloadConfig();
        plugin.startReporter();
        plugin.startPluginListReporter();
        // restartBridge 会先完整 disconnect 旧客户端（取消它的重连任务 / 心跳 / HttpClient），再建新的，
        // 因此新客户端天然清掉了 rejected 状态，可以重新连
        plugin.restartBridge();
        sender.sendMessage("§a配置已重载，上报任务已重启，正在重连双向桥…");
        return true;
    }

    private void replyTo(CommandSender sender, String text) {
        Runnable body = () -> sender.sendMessage(text);
        if (sender instanceof Player player) {
            Schedulers.forPlayer(plugin, player, body);
        } else {
            // 控制台用全局区域线程回消息（Schedulers.forPlayer 要求 Player，不能拿 sender 当玩家）
            Schedulers.global(plugin, body);
        }
    }

    private void help(CommandSender sender) {
        sender.sendMessage("§a工单系统帮助:");
        sender.sendMessage("§6/wm feedback <ID/QQ> <服务器名> <问题描述> §7- 提交工单");
        sender.sendMessage("§6示例: §f/wm feedback Player123 生存服 游戏卡顿严重");
        sender.sendMessage("§6/wm bind <验证码> §7- 用群里的验证码绑定你的游戏账号");
        if (sender.hasPermission("windmoonticket.admin")) {
            sender.sendMessage("§6/wm test §7- 测试与面板的连接");
            sender.sendMessage("§6/wm reload §7- 重载配置文件");
        }
    }
}
