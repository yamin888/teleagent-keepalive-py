# 日志模块：控制台 + data/logs/ta-YYYYMMDD.log（UTF-8，按北京时间分天，保留最近 14 天）
import os
import sys
import threading
from datetime import datetime, timedelta

from .clock import bj_now

_LEVELS = {'DEBUG': 10, 'INFO': 20, 'WARN': 30, 'ERROR': 40}
RETAIN_DAYS = 14  # 长期挂机不让日志无限增长


class Logger:
    def __init__(self, data_dir: str, level: str = 'INFO'):
        self.level = _LEVELS.get(level.upper(), 20)
        self.lock = threading.Lock()
        self.log_dir = os.path.join(data_dir, 'logs')
        os.makedirs(self.log_dir, exist_ok=True)
        self._day = None  # 当前日志日期（北京时间），跨天时清理旧日志
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

    def _cleanup_old_logs(self, today):
        """删除 RETAIN_DAYS 天前的 ta-YYYYMMDD.log；别的文件一律不动"""
        cutoff = datetime.strptime(today, '%Y%m%d').date() - timedelta(days=RETAIN_DAYS)
        try:
            names = os.listdir(self.log_dir)
        except Exception:
            return
        for name in names:
            if not (name.startswith('ta-') and name.endswith('.log') and len(name) == 15):
                continue
            try:
                day = datetime.strptime(name[3:11], '%Y%m%d').date()
            except ValueError:
                continue
            if day < cutoff:
                try:
                    os.remove(os.path.join(self.log_dir, name))
                except Exception:
                    pass

    def _write(self, tag: str, lvl: str, msg: str):
        if _LEVELS[lvl] < self.level:
            return
        # 时间戳按北京时间：与领取 / 定时重启的排程口径一致，Docker（UTC）下日志也不会差 8 小时
        n = bj_now()
        line = f'{n:%Y-%m-%d %H:%M:%S} [{lvl:<5}] [{tag}] {msg}'
        day = f'{n:%Y%m%d}'
        with self.lock:
            if day != self._day:
                self._day = day
                self._cleanup_old_logs(day)
            try:
                print(line, flush=True)
            except Exception:
                pass
            try:
                fp = os.path.join(self.log_dir, f'ta-{day}.log')
                with open(fp, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
            except Exception:
                pass

    def debug(self, tag, msg): self._write(tag, 'DEBUG', msg)
    def info(self, tag, msg): self._write(tag, 'INFO', msg)
    def warn(self, tag, msg): self._write(tag, 'WARN', msg)
    def error(self, tag, msg): self._write(tag, 'ERROR', msg)
