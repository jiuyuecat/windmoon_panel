"""Windmoon Panel 配置模块"""

from .loader import (
    get_config, get_server_config, get_logging_config,
    get_qqbot_config, save_qqbot_config,
)

__all__ = [
    'get_config', 'get_server_config', 'get_logging_config',
    'get_qqbot_config', 'save_qqbot_config',
]
