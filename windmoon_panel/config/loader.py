"""
Config Loader - 配置文件加载器
===============================

支持 YAML 格式配置，自动创建默认配置。
用法:
    from config.loader import get_config, get_server_config, get_logging_config
    cfg = get_config()
    server = get_server_config()
"""

import os
import yaml
from pathlib import Path


CONFIG_DIR = Path(__file__).parent


def _ensure_file(path: Path, default_content: str):
    """如果文件不存在，自动创建默认内容"""
    if not path.exists():
        path.write_text(default_content, encoding="utf-8")


def _load_yaml(path: Path) -> dict:
    """安全加载 YAML，失败返回空字典"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:
        return {}


# ---- 默认配置内容 ----

_DEFAULT_CONFIG = """# Windmoon Panel 通用配置

panel:
  name: "windmoon panel"
  version: "1.0.0"
  author: "xiaoliang"

# 调试模式（开发环境开启，生产环境关闭）
debug: true

# 认证公钥（许可证验证使用）
# 如需更换公钥，请直接修改此处
auth:
  public_key: |
    -----BEGIN PUBLIC KEY-----
    MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAtgXn6ut7K4hpasdBWs97
    ChvHcKXvvx5Wewkp2Ms5pg9XxQFedt/8rAcUrdzo+jD1pY0VzA33T9WR1igP7h0F
    gAGxRJQsSqGDfZ52p0jF2GH515UB52eWTle4Uq27jAFqSj4tRk6YqarCxae3iq46
    Vy6qXkQZFdfp9PgHquHMLA8VzZfCyxdvBZxFnWlIy6BJ3yCOLRf2QgRXXJRZ2VA+
    zz5dJNWDrqUbpp+/DDoeya68iC2E4OOMNsUlM6pufA8ubRj9ZcmXP/K7r/pobgy5
    I+IqCSHPIePCDY6fzH5AXEcfNmAQuNCA33FJu4WU2ls36181THsH3Q/+Dw8KVYfv
    PwIDAQAB
    -----END PUBLIC KEY-----

# 插件目录
plugin_dir: "plugins"

# 账户系统配置
auth:
  enable_registration: true
  default_role: "user"
  require_invite: true
"""

_DEFAULT_SERVER = """# Windmoon Panel 服务器配置

server:
  host: "0.0.0.0"
  port: 56789
"""

_DEFAULT_LOGGING = """# Windmoon Panel 日志配置

logging:
  # 日志级别: DEBUG, INFO, WARNING, ERROR, CRITICAL
  level: "INFO"

  # 是否启用彩色日志（控制台）
  colored: true

  # 是否启用文件日志
  file_logging: true

  # 日志文件目录
  log_dir: "logs"

  # 是否按日期分割日志
  rotate_by_date: true
"""


def get_config() -> dict:
    """获取通用配置"""
    path = CONFIG_DIR / "config.yaml"
    _ensure_file(path, _DEFAULT_CONFIG)
    return _load_yaml(path)


def get_server_config() -> dict:
    """获取服务器配置"""
    path = CONFIG_DIR / "server.yaml"
    _ensure_file(path, _DEFAULT_SERVER)
    return _load_yaml(path)


def get_logging_config() -> dict:
    """获取日志配置"""
    path = CONFIG_DIR / "logging.yaml"
    _ensure_file(path, _DEFAULT_LOGGING)
    return _load_yaml(path)
