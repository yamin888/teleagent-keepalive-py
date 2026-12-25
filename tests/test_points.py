# 积分接口：今日是否已领的判定 + claim_via_api 三步流程
import unittest
from unittest import mock

from helpers import Log, make_session
from ta.points import PointsApi


def api():
    s, _, _, _ = make_session()
    return PointsApi(s, Log())


class TaskCompletedTest(unittest.TestCase):
    def test_claimed_today_signal(self):
        # daily_task.claimed_today 是官方客户端判定「今日已领」的依据
        self.assertTrue(PointsApi._task_completed({'data': {'daily_task': {'claimed_today': True}}}))

    def test_non_boolean_is_ignored(self):
        self.assertFalse(PointsApi._task_completed({'data': {'daily_task': {'claimed_today': 'false'}}}))
        self.assertFalse(PointsApi._task_completed({'data': {'daily_task': {'claimed_today': 1}}}))

    def test_activity_completed_still_works(self):
        dt = {'data': {'activity_data': [{'jump_url': 'https://x/checkTask?type=daily_login',
                                          'action_status': 'completed'}]}}
        self.assertTrue(PointsApi._task_completed(dt))

    def test_empty_or_malformed(self):
        for dt in (None, {}, {'data': None}, {'data': []}, {'data': {'daily_task': 'x'}}, {'data': {'daily_task': []}}):
            self.assertFalse(PointsApi._task_completed(dt), dt)


class ClaimViaApiTest(unittest.TestCase):
    def test_already_claimed_today_skips_claim_call(self):
        a = api()
        a.day_task_raw = lambda: {'data': {'daily_task': {'claimed_today': True}}}
        a.refresh_points = lambda: {'ok': True}
        with mock.patch.object(a, 'claim_daily_login') as claim:
            r = a.claim_via_api()
        self.assertEqual(r['status'], 'already_claimed')
        claim.assert_not_called()

    def test_claim_success(self):
        a = api()
        a.day_task_raw = lambda: {'data': {'daily_task': {'claimed_today': False}}}
        a.claim_daily_login = lambda: {'code': 200, 'data': {'points': 100}}
        a.refresh_points = lambda: {'ok': True}
        self.assertEqual(a.claim_via_api()['status'], 'claimed')

    def test_non_success_response_without_recheck_hit_raises(self):
        a = api()
        a.day_task_raw = lambda: {'data': {'daily_task': {'claimed_today': False}}}
        a.claim_daily_login = lambda: {'code': 500, 'msg': 'already'}
        with self.assertRaisesRegex(RuntimeError, '领取接口返回非成功'):
            a.claim_via_api()


if __name__ == '__main__':
    unittest.main()
