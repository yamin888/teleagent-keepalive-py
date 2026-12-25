# 时间口径：平台按北京时间切日/排程。所有定时与日志统一走这里，不依赖机器时区（Docker 容器默认 UTC）
import time
from datetime import datetime, timedelta, timezone

BJ_TZ = timezone(timedelta(hours=8))
DEFAULT_CLAIM = (8, 5)  # 每日领取默认 08:05
DEFAULT_RESTART = (4, 30)  # 定时重启默认 04:30


def bj_from_ts(ts):
    """UTC 时间戳 → 北京时间（纯函数，便于测试）"""
    return datetime.fromtimestamp(ts, timezone.utc).astimezone(BJ_TZ)


def bj_now():
    return bj_from_ts(time.time())


def parse_hhmm(value, default=DEFAULT_CLAIM):
    """'HH:MM' → (时, 分)；不合法回退 default（面板里可能填任意字符串）"""
    try:
        h, m = str(value or '').strip().split(':')[:2]
        h, m = int(h), int(m)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except Exception:
        pass
    return default
