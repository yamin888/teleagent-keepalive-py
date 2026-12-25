# 时间口径：parse_hhmm 容错 + 北京时间判日不依赖机器时区
import calendar
import unittest
from datetime import datetime

from ta.clock import BJ_TZ, bj_from_ts, parse_hhmm


class ParseHhmmTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(parse_hhmm('08:05'), (8, 5))
        self.assertEqual(parse_hhmm(' 8:5 '), (8, 5))
        self.assertEqual(parse_hhmm('00:00'), (0, 0))
        self.assertEqual(parse_hhmm('23:59:00'), (23, 59))

    def test_invalid_falls_back_to_default(self):
        # 面板里可能填任意字符串；以前填成 '8' 会让账号线程每 10 秒抛一次异常
        for bad in ('8', 'abc', '24:00', '08:60', '', None, '八点'):
            self.assertEqual(parse_hhmm(bad), (8, 5), bad)
        self.assertEqual(parse_hhmm('x', (4, 30)), (4, 30))


class BeijingTimeTest(unittest.TestCase):
    def test_epoch_is_8am_in_beijing(self):
        self.assertEqual(bj_from_ts(0), datetime(1970, 1, 1, 8, 0, tzinfo=BJ_TZ))

    def test_day_rolls_at_16_00_utc(self):
        # UTC 16:00 = 北京次日 0 点：判「今天」按平台口径，不看机器时区
        ts = calendar.timegm((2026, 12, 25, 15, 59, 0, 0, 0, 0))
        self.assertEqual(bj_from_ts(ts).strftime('%Y-%m-%d %H:%M'), '2026-12-25 23:59')
        self.assertEqual(bj_from_ts(ts + 60).strftime('%Y-%m-%d %H:%M'), '2026-12-26 00:00')


if __name__ == '__main__':
    unittest.main()
