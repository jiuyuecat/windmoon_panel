"""
Windmoon Panel API 模块
============================

结构:
- standard.py : MainAppAPI (标准API,插件常用功能)
- core.py     : CoreAPI   (核心API,底层控制)
"""

from .core import CoreAPI
from .standard import MainAppAPI

__all__ = ['CoreAPI', 'MainAppAPI']
