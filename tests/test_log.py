# 日志：北京时间分天 + 只清理 14 天前的 ta-YYYYMMDD.log
import os
import tempfile
import unittest
from unittest import mock

from helpers import bj
from ta.log import Logger


class LoggerTest(unittest.TestCase):
    def test_beijing_timestamp_and_daily_file(self):
        d = tempfile.mkdtemp()
        with mock.patch('ta.log.bj_now', return_value=bj('2026-12-26', 8, 5, 9)), mock.patch('builtins.print'):
            Logger(d).info('T', '你好')
        with open(os.path.join(d, 'logs', 'ta-20261226.log'), encoding='utf-8') as f:
            line = f.read()
        self.assertTrue(line.startswith('2026-12-26 08:05:09 [INFO ] [T] 你好'), line)

    def test_old_logs_are_pruned_and_others_kept(self):
        d = tempfile.mkdtemp()
        logs = os.path.join(d, 'logs')
        os.makedirs(logs)
        keep = ['ta-20261212.log', 'ta-20200101.txt', 'other-20200101.log', 'ta-notes.log', 'ta-2026121.log']
        stale = ['ta-20261211.log', 'ta-20200101.log']  # 15 天前及更早
        for name in keep + stale:
            open(os.path.join(logs, name), 'w').close()
        with mock.patch('ta.log.bj_now', return_value=bj('2026-12-26', 8)), mock.patch('builtins.print'):
            Logger(d).info('T', 'x')
        names = os.listdir(logs)
        for name in keep + ['ta-20261226.log']:
            self.assertIn(name, names)
        for name in stale:
            self.assertNotIn(name, names)


if __name__ == '__main__':
    unittest.main()
