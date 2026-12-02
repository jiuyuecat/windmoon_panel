package org.windmoon;

final class BridgeProtocol {
    static final int OP_HELLO = 0;
    static final int OP_IDENTIFY = 1;
    static final int OP_HEARTBEAT = 2;
    static final int OP_IDENTIFY_SUCCESS = 3;
    static final int OP_PACKET = 4;
    static final int OP_CALLBACK = 5;

    static final String EXEC_RUN_COMMAND = "RUN_COMMAND";
    static final String EXEC_GET_SERVER_INFO = "GET_SERVER_INFO";
    static final String EXEC_PLAYER_LIST = "PLAYER_LIST";
    static final String EXEC_PAPI_QUERY = "PLACEHOLDER_API_QUERY";
    static final String EXEC_SEND_TO_CHAT = "SEND_TO_CHAT";
    static final String EXEC_SEND_TO_PLAYER = "SEND_TO_PLAYER";
    static final String EXEC_BIND_SUCCESS_NOTIFY = "BIND_SUCCESS_NOTIFY";
    static final String EXEC_UNBIND_NOTIFY = "UN_BIND_NOTIFY";
    static final String EXEC_CROSS_BIND_NOTIFY = "CROSS_BIND_NOTIFY";
    static final String EXEC_SYNC_SETTINGS_UPDATED = "SYNC_SETTINGS_UPDATED";
    static final String EXEC_KICK_PLAYER = "KICK_PLAYER";
    static final String EXEC_GET_PLAYER_SKIN = "GET_PLAYER_SKIN";

    static final String EXEC_PLAYER_JOIN = "PLAYER_JOIN";
    static final String EXEC_REPORT_PLAYER = "REPORT_PLAYER";
    static final String EXEC_SERVER_STATE_CHANGED = "SERVER_STATE_CHANGED";
    static final String EXEC_DATA_RECORD = "DATA_RECORD";
    static final String EXEC_SYNC_MESSAGE = "SYNC_MESSAGE";
    static final String EXEC_SYNC_DEATH_MESSAGE = "SYNC_DEATH_MESSAGE";
    static final String EXEC_SYNC_ENTER_EXIT_MESSAGE = "SYNC_ENTER_EXIT_MESSAGE";
    static final String EXEC_QUERY_BIND_STATUS = "QUERY_BIND_STATUS";
    static final String EXEC_START_BIND = "START_BIND";
    static final String EXEC_CONFIRM_BIND = "CONFIRM_BIND";
    static final String EXEC_GET_BIND_INFO = "GET_BIND_INFO";
    static final String EXEC_IS_AUTHENTICATED = "IS_AUTHENTICATED";
    static final String EXEC_SUBMIT_TICKET = "SUBMIT_TICKET";
    static final String EXEC_PLUGIN_LIST = "PLUGIN_LIST";

    static final int RECORD_JOIN = 0;
    static final int RECORD_OTHER = 1;
    static final int RECORD_CHAT = 2;
    static final int RECORD_DEATH = 4;
    static final int RECORD_ACHIEVEMENT = 5;

    private BridgeProtocol() {
    }
}
