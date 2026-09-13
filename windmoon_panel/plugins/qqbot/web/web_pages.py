import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 薄聚合层：各后台页面已拆分到 pages/ 子包，这里 re-export 以保持
# main.py 的 `from web_pages import (...)` 接口不变。
from pages.forbidden_words import _get_forbidden_words_html
from pages.bottles import _get_bottles_html
from pages.quotes import _get_quotes_html
from pages.wordcloud import _get_wordcloud_html
from pages.status import _get_status_html
from pages.lottery import _get_lottery_html
from pages.penalty import _get_penalty_html
from pages.ban_query import _get_ban_query_html
from pages.ban_feedback import _get_ban_feedback_html
