# 领取调度：到点判定 / 失败重试 / 防重入 / 全局领取参数 / 定时重启 / 主循环首拍
import calendar
import time
import unittest
from unittest import mock

from helpers import Log, SpyNotifier, bj, freeze, make_session, stub_claim

DAY = '2026-12-26'
CLAIMED = {'status': 'claimed', 'balance': 300}


class ClaimScheduleTest(unittest.TestCase):
    def test_not_due_before_claim_time(self):
        s, _, saved, _ = make_session()
        calls = stub_claim(s, result=CLAIMED)
        with freeze(bj(DAY, 8, 4)):
            self.assertIsNone(s.maybe_claim())
        self.assertEqual((calls, saved), ([], []))

    def test_due_claims_persists_then_notifies(self):
        sp = SpyNotifier()
        s, _, saved, _ = make_session(sp)
        stub_claim(s, result=CLAIMED)
        with freeze(bj(DAY, 8, 5)):
            r = s.maybe_claim()
        self.assertEqual(r['status'], 'claimed')
        self.assertEqual(s.state['last_claim_date'], DAY)
        self.assertEqual(saved, [True])
        self.assertEqual(s.state['claim_history'][0]['status'], 'claimed')
        self.assertEqual(sp.kinds(), ['claim'])
        self.assertFalse(s.claiming)

    def test_already_claimed_today_is_skipped(self):
        s, _, saved, _ = make_session(state={'last_claim_date': DAY})
        calls = stub_claim(s, result=CLAIMED)
        with freeze(bj(DAY, 9)):
            self.assertIsNone(s.maybe_claim())
            self.assertIsNone(s.maybe_claim(catchup=True))
        self.assertEqual((calls, saved), ([], []))

    def test_catchup_claims_immediately_even_before_claim_time(self):
        s, _, _, _ = make_session()
        stub_claim(s, result=CLAIMED)
        with freeze(bj(DAY, 7, 0)):
            self.assertEqual(s.maybe_claim(catchup=True)['status'], 'claimed')

    def test_force_ignores_guards(self):
        s, _, _, _ = make_session(state={'last_claim_date': DAY})
        calls = stub_claim(s, result=CLAIMED)
        s._skip_day = DAY
        with freeze(bj(DAY, 3, 0)):
            self.assertEqual(s.maybe_claim(force=True)['status'], 'claimed')
        self.assertEqual(len(calls), 1)

    def test_skip_day_blocks_scheduled_claim(self):
        s, _, saved, _ = make_session()
        calls = stub_claim(s, result=CLAIMED)
        s._skip_day = DAY
        with freeze(bj(DAY, 9)):
            self.assertIsNone(s.maybe_claim())
        self.assertEqual((calls, saved), ([], []))

    def test_due_uses_beijing_time_regardless_of_machine_tz(self):
        # UTC 17:00 = 北京次日 01:00：北京已是 12-26、过了 00:30，UTC 还是 12-25
        ts = calendar.timegm((2026, 12, 25, 17, 0, 0, 0, 0, 0))
        s, _, _, _ = make_session(acc={'claim_time': '00:30'})
        stub_claim(s, result=CLAIMED)
        with mock.patch('ta.clock.time.time', return_value=ts):
            r = s.maybe_claim()
        self.assertEqual(r['status'], 'claimed')
        self.assertEqual(s.state['last_claim_date'], '2026-12-26')

    def test_bad_claim_time_falls_back_to_default(self):
        s, _, _, _ = make_session(acc={'claim_time': '8'})
        calls = stub_claim(s, result=CLAIMED)
        with freeze(bj(DAY, 8, 4)):
            self.assertIsNone(s.maybe_claim())
        with freeze(bj(DAY, 8, 5)):
            self.assertEqual(s.maybe_claim()['status'], 'claimed')
        self.assertEqual(len(calls), 1)


class ClaimFailureTest(unittest.TestCase):
    def test_failure_is_recorded_persisted_and_notified_once(self):
        sp = SpyNotifier()
        s, log, saved, _ = make_session(sp)
        stub_claim(s, error=RuntimeError('领取接口返回非成功'))
        with freeze(bj(DAY, 8, 5)):
            r = s.maybe_claim()
        self.assertEqual(r['status'], 'error')
        self.assertIn('last_fail_at', s.state)
        self.assertEqual(saved, [True])  # 以前失败分支不落盘，重启后退避窗口和失败记录就丢了
        self.assertEqual(s.state['claim_history'][0]['status'], 'error')
        self.assertEqual(sp.kinds(), ['claim-fail'])
        self.assertTrue(log.has('ERROR', '领取异常'))
        self.assertFalse(s.claiming)

    def test_retry_after_backoff_and_no_spam_while_failing(self):
        # 以前到点失败后当天不会再试（30 分钟退避的逻辑没有任何调用方触发），只能手动点或重启
        sp = SpyNotifier()
        s, log, _, _ = make_session(sp)
        calls = stub_claim(s, error=RuntimeError('boom'))
        with freeze(bj(DAY, 8, 5)):
            s.maybe_claim()
            self.assertEqual((len(calls), sp.kinds()), (1, ['claim-fail']))
            self.assertIsNone(s.maybe_claim())  # 30 分钟退避窗口内不重试
            s.state['last_fail_at'] = time.time() - 1801
            s.maybe_claim()  # 窗口过了：账号线程下一拍自动重试
            self.assertEqual((len(calls), sp.kinds()), (2, ['claim-fail']))  # 持续失败不再推
            self.assertTrue(log.has('WARN', '重试仍失败'))
            stub_claim(s, result={'status': 'claimed', 'balance': 5})
            s.state['last_fail_at'] = time.time() - 1801
            self.assertEqual(s.maybe_claim()['status'], 'claimed')
            self.assertEqual(sp.kinds(), ['claim-fail', 'claim'])
            self.assertNotIn('last_fail_at', s.state)
            stub_claim(s, error=RuntimeError('again'))
            s.maybe_claim(force=True)  # 成功之后再失败，重新通知
            self.assertEqual(sp.kinds(), ['claim-fail', 'claim', 'claim-fail'])

    def test_failure_next_day_notifies_again(self):
        sp = SpyNotifier()
        s, _, _, _ = make_session(sp)
        stub_claim(s, error=RuntimeError('boom'))
        with freeze(bj(DAY, 8, 5)):
            s.maybe_claim()
        with freeze(bj('2026-12-27', 8, 5)):
            s.maybe_claim()
        self.assertEqual(sp.kinds(), ['claim-fail', 'claim-fail'])


class ClaimReentrancyTest(unittest.TestCase):
    def test_busy_while_another_claim_is_running(self):
        s, _, _, _ = make_session()
        calls = stub_claim(s, result=CLAIMED)
        s._claim_lock.acquire()
        try:
            with freeze(bj(DAY, 9)):
                self.assertEqual(s.maybe_claim(force=True), {'status': 'busy'})
            self.assertEqual(calls, [])
        finally:
            s._claim_lock.release()
        with freeze(bj(DAY, 9)):
            self.assertEqual(s.maybe_claim()['status'], 'claimed')

    def test_lock_is_released_after_failure(self):
        s, _, _, _ = make_session()
        stub_claim(s, error=RuntimeError('boom'))
        with freeze(bj(DAY, 9)):
            s.maybe_claim()
        self.assertTrue(s._claim_lock.acquire(blocking=False))
        s._claim_lock.release()


class PointsSettingsTest(unittest.TestCase):
    """面板「全局配置 → 领取参数」以前只写进配置文件，没有任何代码读取"""

    def test_account_override_wins_and_global_updates_are_hot(self):
        s, _, _, g = make_session(acc={'claim_time': '09:30'},
                                  points={'claim_time': '10:00', 'poll_minutes': 5})
        self.assertEqual(s.claim_time, '09:30')  # 账号显式设置优先
        g['claim_time'], g['poll_minutes'] = '11:00', 7  # 面板保存 = 原地更新同一个 dict
        self.assertEqual((s.claim_time, s.poll_min), ('09:30', 7))

    def test_stock_default_follows_global(self):
        # 账号里仍是出厂默认 08:05（安装脚本 / 面板自动写入）= 没单独设置，跟随全局
        s, _, _, _ = make_session(acc={'claim_time': '08:05'}, points={'claim_time': '10:00'})
        self.assertEqual(s.claim_time, '10:00')
        s, _, _, _ = make_session(points={'claim_time': '10:00'})
        self.assertEqual(s.claim_time, '10:00')
        s, _, _, _ = make_session()
        self.assertEqual(s.claim_time, '08:05')
        self.assertEqual(s.status()['claim_time'], '08:05')

    def test_catchup_and_poll_values(self):
        self.assertIs(make_session(points={'catchup_on_start': False})[0].catchup_on_start, False)
        self.assertIs(make_session(points={'catchup_on_start': 'false'})[0].catchup_on_start, False)
        self.assertIs(make_session(acc={'catchup_on_start': True}, points={'catchup_on_start': False})[0].catchup_on_start, True)
        self.assertIs(make_session()[0].catchup_on_start, True)
        self.assertEqual(make_session(points={'poll_minutes': 'abc'})[0].poll_min, 10)
        self.assertEqual(make_session(points={'poll_minutes': 0})[0].poll_min, 2)


class RestartPlanTest(unittest.TestCase):
    def _session(self, plan):
        s, _, _, _ = make_session()
        s.instance_id = 'i1'
        s.restart_plan.update(plan)
        return s

    def test_fires_once_a_day_at_beijing_time(self):
        s = self._session({'enabled': True, 'mode': 'daily', 'time': '04:30'})
        with mock.patch.object(s.ka, 'platform_restart') as restart:
            with freeze(bj(DAY, 4, 29)):
                s._check_restart_plan()
            restart.assert_not_called()
            with freeze(bj(DAY, 4, 30)):
                s._check_restart_plan()
                s._check_restart_plan()  # 同一天不重复
            self.assertEqual(restart.call_count, 1)
        self.assertEqual(s.state['last_restart_date'], DAY)

    def test_weekly_mode_checks_weekday(self):
        today_wd = bj(DAY, 4, 30).weekday()
        s = self._session({'enabled': True, 'mode': 'weekly', 'time': '04:30', 'weekday': (today_wd + 1) % 7})
        with mock.patch.object(s.ka, 'platform_restart') as restart:
            with freeze(bj(DAY, 4, 30)):
                s._check_restart_plan()
                restart.assert_not_called()
                s.restart_plan['weekday'] = today_wd
                s._check_restart_plan()
                self.assertEqual(restart.call_count, 1)

    def test_skipped_while_claiming_or_with_bad_time(self):
        s = self._session({'enabled': True, 'mode': 'daily', 'time': 'later'})
        s.claiming = True
        with mock.patch.object(s.ka, 'platform_restart') as restart:
            with freeze(bj(DAY, 4, 30)):  # 时间填错 → 按 04:30
                s._check_restart_plan()
                restart.assert_not_called()
                s.claiming = False
                s._check_restart_plan()
                self.assertEqual(restart.call_count, 1)


class RunLoopTest(unittest.TestCase):
    def _run_one_tick(self, s):
        """让账号线程主循环恰好跑一拍（登录 / 保活 / 积分轮询全部打桩）"""
        s.ensure_fresh = lambda: False
        s.keepalive_round = lambda source='': None
        polled = []
        s.api.refresh_points = lambda: polled.append(1)
        s.stop_event.clear()
        with mock.patch.object(s.stop_event, 'wait', side_effect=lambda timeout=None: s.stop_event.set()):
            s.run()
        return polled

    def test_catchup_on_start(self):
        s, log, _, _ = make_session(points={'catchup_on_start': True})
        claims = []
        s.maybe_claim = lambda force=False, catchup=False: claims.append(catchup)
        with freeze(bj(DAY, 7, 0)):
            polled = self._run_one_tick(s)
        self.assertEqual((claims, polled), ([True, False], [1]))  # 启动补跑 + 当拍例行检查
        self.assertIsNone(s._skip_day)

    def test_no_catchup_after_claim_time_waits_until_tomorrow(self):
        s, log, _, _ = make_session(points={'catchup_on_start': False})
        with freeze(bj(DAY, 9, 0)):
            self._run_one_tick(s)
        self.assertEqual(s._skip_day, DAY)
        self.assertFalse(log.has('ERROR'))

    def test_no_catchup_but_started_within_claim_minute_still_claims(self):
        # 08:05:20 启动、领取时间 08:05：算到点，不算「已过」
        s, _, _, _ = make_session(points={'catchup_on_start': False})
        stub_claim(s, result=CLAIMED)
        with freeze(bj(DAY, 8, 5, 20)):
            self._run_one_tick(s)
        self.assertIsNone(s._skip_day)
        self.assertEqual(s.state['last_claim_date'], DAY)

    def test_bad_claim_time_does_not_break_loop(self):
        # 以前 claim_time 填成 '8' 会让每拍抛异常，积分轮询和定时重启检查都被带掉
        s, log, _, _ = make_session(acc={'claim_time': '8'}, points={'catchup_on_start': False})
        with freeze(bj(DAY, 7, 0)):
            polled = self._run_one_tick(s)
        self.assertEqual(polled, [1])
        self.assertFalse(log.has('ERROR'))


if __name__ == '__main__':
    unittest.main()
