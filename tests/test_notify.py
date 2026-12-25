# 通知：Notifier 的冷却 / 投递，以及 AccountSession.notify() 的转发与隔离（issue #1）
import time
import unittest
from unittest import mock

from helpers import Log, SpyNotifier, WEBHOOK, make_session, ok_post, recording_post, stub_claim
from ta.notify import Notifier


def notifier(**cfg):
    return Notifier({'enabled': True, 'wecom_webhook': WEBHOOK, 'cooldown_min': 30, **cfg}, Log())


class NotifierCooldownTest(unittest.TestCase):
    def test_cooldown_is_per_key(self):
        n = notifier()
        with mock.patch('ta.notify.requests.post', return_value=ok_post()) as post:
            n.event('claim:a', 't')
            n.event('claim:a', 't')  # 30 分钟冷却内
            self.assertEqual(post.call_count, 1)
            n.last_at['claim:a'] = time.time() - 31 * 60
            n.event('claim:a', 't')
            self.assertEqual(post.call_count, 2)
            n.event('claim:b', 't')  # 不同账号各自冷却
            self.assertEqual(post.call_count, 3)

    def test_config_cooldown_is_the_floor(self):
        # 配置 120 分钟、事件自带 60 分钟：取较大值，调用点不能绕开面板里设置的冷却
        n = notifier(cooldown_min=120)
        with mock.patch('ta.notify.requests.post', return_value=ok_post()) as post:
            n.event('claim:a', 't', cooldown_override=3600)
            n.last_at['claim:a'] = time.time() - 90 * 60
            n.event('claim:a', 't', cooldown_override=3600)
            self.assertEqual(post.call_count, 1)
            n.event('claim:b', 't', cooldown_override=7200)
            n.last_at['claim:b'] = time.time() - 90 * 60
            n.event('claim:b', 't', cooldown_override=7200)
            self.assertEqual(post.call_count, 2)

    def test_override_zero_means_no_cooldown(self):
        n = notifier()
        with mock.patch('ta.notify.requests.post', return_value=ok_post()) as post:
            n.event('k', 't', cooldown_override=0)
            n.event('k', 't', cooldown_override=0)
            self.assertEqual(post.call_count, 2)

    def test_disabled_sends_nothing(self):
        n = notifier(enabled=False)
        with mock.patch('ta.notify.requests.post') as post:
            n.event('k', 't')
            post.assert_not_called()

    def test_inflight_key_is_deduped(self):
        n = notifier()
        n._inflight.add('k')
        with mock.patch('ta.notify.requests.post') as post:
            n.event('k', 't')
            post.assert_not_called()

    def test_configure_is_hot_and_tolerates_bad_values(self):
        n = notifier(cooldown_min=120)
        self.assertEqual(n.cooldown, 7200)
        n.configure({'enabled': True, 'wecom_webhook': 'https://x.test/h', 'cooldown_min': 'abc'})
        self.assertEqual((n.cooldown, n.webhook), (1800, 'https://x.test/h'))
        n.configure({'enabled': True, 'wecom_webhook': WEBHOOK, 'cooldown_min': '5'})
        self.assertEqual(n.cooldown, 300)


class NotifierDeliveryTest(unittest.TestCase):
    def test_failed_send_does_not_consume_cooldown(self):
        # 以前先记冷却再发送：一次网络抖动，这条告警在整个冷却期内就永久丢了
        n = notifier(cooldown_min=60)
        with mock.patch('ta.notify.requests.post', side_effect=[OSError('boom'), ok_post()]) as post:
            n.event('claim-fail:a', 't')
            self.assertEqual(post.call_count, 1)
            self.assertNotIn('claim-fail:a', n.last_at)
            n.fail_at['claim-fail:a'] = time.time() - Notifier.FAIL_RETRY_SEC - 1  # 短退避过后
            n.event('claim-fail:a', 't')
            self.assertEqual(post.call_count, 2)
            self.assertIn('claim-fail:a', n.last_at)

    def test_failed_send_is_debounced(self):
        n = notifier()
        with mock.patch('ta.notify.requests.post', side_effect=OSError('boom')) as post:
            n.event('k', 't')
            n.event('k', 't')
            self.assertEqual(post.call_count, 1)

    def test_response_is_checked(self):
        # 以前不看应答：webhook 填错也记一条「通知已发送」
        n = notifier()
        bad = ok_post(93000, 'invalid webhook url')
        http500 = mock.Mock(status_code=500)
        with mock.patch('ta.notify.requests.post', side_effect=[bad, ok_post(), http500]) as post:
            self.assertEqual(n.send('a'), (False, 'errcode=93000 invalid webhook url'))
            self.assertEqual(n.send('b'), (True, None))
            self.assertEqual(n.send('c'), (False, 'HTTP 500'))
        self.assertEqual(post.call_count, 3)

    def test_non_json_200_counts_as_success(self):
        m = mock.Mock(status_code=200)
        m.json.side_effect = ValueError('not json')
        with mock.patch('ta.notify.requests.post', return_value=m):
            self.assertEqual(notifier().send('x'), (True, None))

    def test_send_without_webhook_or_with_explicit_one(self):
        self.assertEqual(Notifier({'enabled': False}, Log()).send('x'), (False, '未配置 webhook'))
        with mock.patch('ta.notify.requests.post', return_value=ok_post()) as post:
            Notifier({'enabled': False}, Log()).send('测试', 'd', webhook='https://example.test/hook')
            self.assertEqual(post.call_args[0][0], 'https://example.test/hook')


class SessionNotifyTest(unittest.TestCase):
    def test_forwarded_in_minutes_with_per_account_key_and_title(self):
        sp = SpyNotifier()
        s, _, _, _ = make_session(sp, acc={'name': '小号'})
        s.notify('claim', '积分已领取', '详情', 60)
        s.notify('down', '云电脑掉线', '详情')
        self.assertEqual(sp.calls, [
            ('claim:user001', '[小号] 积分已领取', '详情', 3600),
            ('down:user001', '[小号] 云电脑掉线', '详情', None),
        ])

    def test_notify_error_is_logged_not_raised(self):
        # 通知是旁路：通道抛异常不能反过来把领取 / 保活结果带成失败
        s, log, _, _ = make_session(SpyNotifier(raise_with=TypeError('notify boom')))
        s.notify('claim', 't')
        self.assertTrue(log.has('WARN', 'notify boom'))

    def test_multi_account_claims_each_notify_once(self):
        # 以前所有账号共用冷却键：3 个账号都领取成功，只发得出 1 条通知，还看不出是谁的
        n = notifier()
        posts = []
        with mock.patch('ta.notify.requests.post', side_effect=recording_post(posts)):
            for i, name in enumerate(['acctA', 'acctB', 'acctC']):
                s, _, _, _ = make_session(n, acc={'login_name': name})
                stub_claim(s, result={'status': 'claimed', 'balance': 100 * (i + 1)})
                s.maybe_claim(force=True)
        self.assertEqual(len(posts), 3)
        self.assertIn('[acctA] 积分已领取', posts[0])
        self.assertIn('[acctC] 积分已领取', posts[2])


if __name__ == '__main__':
    unittest.main()
