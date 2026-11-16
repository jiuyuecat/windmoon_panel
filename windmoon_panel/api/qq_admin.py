"""
OneBot v11 QQ 连接的后台接口
============================

QQ 连接（OneBot v11 协议）的 HTTP 管理接口，三个路由都挂了管理员校验：

    GET  /api/admin/qq             读设置 + 当前连接状态
    POST /api/admin/qq             保存设置（可选择保存后立即重连）
    POST /api/admin/qq/reconnect   不保存，只重新连一次

**只做 HTTP 适配**：路由本身不碰连接实现，`get_status` / `restart` 两个
回调由 `main.py` 注入（实现见 `core/qq_connection.py`）。界面放在哪张卡片
由前端决定，这里不关心。

设置存在 `config/qqbot.yaml`，由 `config.loader` 读写（见那里的说明：
为什么不塞进 config.yaml、为什么注释不会丢）。
"""

import logging
from typing import Callable, Optional

import flask


def register_qq_admin_routes(app, guard: Callable, get_status: Callable,
                             restart: Callable, log: Optional[logging.Logger] = None):
    """
    注册 QQ 连接管理路由。

    `guard`       面板的 require_admin 装饰器
    `get_status`  无参可调用，返回状态 dict（含 settings）
    `restart`     无参可调用，重读配置并重连，返回 (ok, message)
    """
    def _log(level, msg):
        if log:
            try:
                getattr(log, level, log.info)(msg)
            except Exception:
                pass

    def get_settings():
        try:
            data = get_status()
            return flask.jsonify({'success': True, **data})
        except Exception as e:
            _log('error', f'读取 QQ 设置失败: {type(e).__name__}: {e}')
            return flask.jsonify({
                'success': False, 'message': f'读取失败: {type(e).__name__}: {e}'
            }), 500

    def save_settings():
        from config import as_bool, get_qqbot_config, save_qqbot_config

        payload = flask.request.get_json(silent=True)
        if not isinstance(payload, dict):
            return flask.jsonify({
                'success': False,
                'message': '请求体必须是 JSON 对象'
            }), 400

        current = get_qqbot_config()
        # 只接受白名单字段，避免前端塞进来的东西被写进配置文件
        for key in ('enabled', 'url', 'token', 'reconnect_delay', 'heartbeat'):
            if key in payload:
                current[key] = payload[key]

        try:
            saved = save_qqbot_config(current)
        except PermissionError:
            return flask.jsonify({
                'success': False,
                'message': '没有写权限，请检查 config/qqbot.yaml 的属主/权限: '
                           'sudo chown -R <面板用户>:<面板用户组> config/'
            }), 500
        except OSError as e:
            return flask.jsonify({'success': False, 'message': f'写入失败: {e}'}), 500

        _log('info', f'QQ 连接设置已保存: enabled={saved["enabled"]}, url={saved["url"]}')

        # 默认保存后立刻重连 —— 用户在界面上改完地址，期待的就是它马上生效，
        # 而不是「保存成功，请自己重启」。想要只存不连的话传 reconnect=false。
        reconnect = as_bool(payload.get('reconnect', True), True)
        ok = True
        message = '已保存'
        if reconnect:
            # 按 restart 返回的 ok 摆状态：重连失败时 success=False，
            # 失败原因（extra）放进 message 给前端显示
            ok, extra = restart()
            message = (f'已保存并重连。{extra}' if ok
                       else f'已保存，但重连失败: {extra}')

        return flask.jsonify({
            'success': ok, 'message': message, 'settings': saved,
            **(get_status() if reconnect else {}),
        })

    def reconnect():
        try:
            ok, message = restart()
        except Exception as e:
            _log('error', f'QQ 重连失败: {type(e).__name__}: {e}')
            return flask.jsonify({
                'success': False, 'message': f'重连失败: {type(e).__name__}: {e}'
            }), 500
        return flask.jsonify({'success': bool(ok), 'message': message, **get_status()})

    app.add_url_rule('/api/admin/qq', 'admin_qq_get', guard(get_settings), methods=['GET'])
    app.add_url_rule('/api/admin/qq', 'admin_qq_save', guard(save_settings), methods=['POST'])
    app.add_url_rule('/api/admin/qq/reconnect', 'admin_qq_reconnect',
                     guard(reconnect), methods=['POST'])
    _log('debug', 'QQ 连接管理接口已注册: /api/admin/qq')
