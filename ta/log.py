# 日志模块：控制台 + data/logs/ta-YYYYMMDD.log（UTF-8）
import os
import sys
import time
import threading

_LEVELS = {'DEBUG': 10, 'INFO': 20, 'WARN': 30, 'ERROR': 40}


class Logger:
    def __init__(self, data_dir: str, level: str = 'INFO'):
        self.level = _LEVELS.get(level.upper(), 20)
        self.lock = threading.Lock()
        self.log_dir = os.path.join(data_dir, 'logs')
        os.makedirs(self.log_dir, exist_ok=True)
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
            sys.stderr.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

    def _write(self, tag: str, lvl: str, msg: str):
        if _LEVELS[lvl] < self.level:
            return
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        line = f'{now} [{lvl:<5}] [{tag}] {msg}'
        with self.lock:
            try:
                print(line, flush=True)
            except Exception:
                pass
            try:
                fp = os.path.join(self.log_dir, f'ta-{time.strftime("%Y%m%d")}.log')
                with open(fp, 'a', encoding='utf-8') as f:
                    f.write(line + '\n')
            except Exception:
                pass

    def debug(self, tag, msg): self._write(tag, 'DEBUG', msg)
    def info(self, tag, msg): self._write(tag, 'INFO', msg)
    def warn(self, tag, msg): self._write(tag, 'WARN', msg)
    def error(self, tag, msg): self._write(tag, 'ERROR', msg)
