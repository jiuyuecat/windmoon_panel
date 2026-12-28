package org.windmoon;

/**
 * 桥协议常量。只保留代码里真的在用的：opcode、插件实际收发的 exec_op、DATA_RECORD 的 type、
 * 面板会回的错误码。与面板侧 {@code core/mc/protocol.py} 一一对应，改任何一边都要同步另一边。
 *
 * <p>面板还接受、但本插件从没发过的 exec_op（REPORT_PLAYER / QUERY_BIND_STATUS / START_BIND /
 * GET_BIND_INFO 等）不在这里列 —— 列了也只是没人引用的死常量，看协议文档即可。
 */
final class BridgeProtocol {
    // ---- 顶层 op ----
    static final int OP_HELLO = 0;
    static final int OP_IDENTIFY = 1;
    static final int OP_HEARTBEAT = 2;
    static final int OP_IDENTIFY_SUCCESS = 3;
    static final int OP_PACKET = 4;
    static final int OP_CALLBACK = 5;

    // ---- 面板 → 插件（下行动作，BridgeActions 里处理）----
    static final String EXEC_RUN_COMMAND = "RUN_COMMAND";
    static final String EXEC_GET_SERVER_INFO = "GET_SERVER_INFO";
    static final String EXEC_PLAYER_LIST = "PLAYER_LIST";
    static final String EXEC_PAPI_QUERY = "PLACEHOLDER_API_QUERY";
    static final String EXEC_SEND_TO_CHAT = "SEND_TO_CHAT";
    static final String EXEC_SEND_TO_PLAYER = "SEND_TO_PLAYER";
    static final String EXEC_KICK_PLAYER = "KICK_PLAYER";
    static final String EXEC_BIND_SUCCESS_NOTIFY = "BIND_SUCCESS_NOTIFY";
    static final String EXEC_UNBIND_NOTIFY = "UN_BIND_NOTIFY";
    static final String EXEC_CROSS_BIND_NOTIFY = "CROSS_BIND_NOTIFY";

    // ---- 插件 → 面板（上行动作）----
    static final String EXEC_PLAYER_JOIN = "PLAYER_JOIN";
    static final String EXEC_SERVER_STATE_CHANGED = "SERVER_STATE_CHANGED";
    static final String EXEC_PLUGIN_LIST = "PLUGIN_LIST";
    static final String EXEC_DATA_RECORD = "DATA_RECORD";
    static final String EXEC_SYNC_MESSAGE = "SYNC_MESSAGE";
    static final String EXEC_SYNC_DEATH_MESSAGE = "SYNC_DEATH_MESSAGE";
    static final String EXEC_SYNC_ENTER_EXIT_MESSAGE = "SYNC_ENTER_EXIT_MESSAGE";
    static final String EXEC_CONFIRM_BIND = "CONFIRM_BIND";
    static final String EXEC_IS_AUTHENTICATED = "IS_AUTHENTICATED";
    static final String EXEC_SUBMIT_TICKET = "SUBMIT_TICKET";

    /** DATA_RECORD 的 type 取值沿用 EasyBot，直接进面板的 player_record.type */
    static final int RECORD_JOIN = 0;
    static final int RECORD_OTHER = 1;
    static final int RECORD_DEATH = 4;

    /** 面板鉴权失败时在 CallBack 里给(error 字段)的错误码，随后以 close code 4001 关连接 */
    static final String ERROR_BAD_TOKEN = "BAD_TOKEN";

    private BridgeProtocol() {
    }
}
