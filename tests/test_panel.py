# 面板接口：测试通知 / 手动领取去重（需要 fastapi + httpx）
import types
import unittest
from unittest import mock

from helpers import Log, WEBHOOK, ok_post

try:
    from fastapi.testclient import TestClient
    HAS_FASTAPI = True
except ImportError:  # 没装面板依赖时跳过
    HAS_FASTAPI = False


class FakeSession:
    def __init__(self):
        self.last_result = None
        self.jwt = 'token'

    def maybe_claim(self, force=False, catchup=False):
        return self.last_result


def build_app(webhook=WEBHOOK):
    from ta.notify import Notifier
    from ta.panel import build_app as real_build_app
    s = FakeSession()
    runner = types.SimpleNamespace(find=lambda idx: s if idx == 0 else None,
                                   notifier=Notifier({'enabled': bool(webhook), 'wecom_webhook': webhook}, Log()))
    return real_build_app(runner, {'panel': {'user': 'admin', 'password': 'pw'}}, Log()), s


@unittest.skipUnless(HAS_FASTAPI, '需要 fastapi + httpx：pip install fastapi httpx')
class PanelApiTest(unittest.TestCase):
    AUTH = ('admin', 'pw')

    def test_notify_test_uses_webhook_from_body(self):
        app, _ = build_app(webhook='')
        with TestClient(app) as c, mock.patch('ta.notify.requests.post', return_value=ok_post()) as post:
            r = c.post('/api/notify/test', json={'wecom_webhook': 'https://example.test/hook'}, auth=self.AUTH)
        self.assertEqual((r.status_code, r.json()), (200, {'ok': True}))
        self.assertEqual(post.call_args[0][0], 'https://example.test/hook')
        self.assertIn('测试消息', post.call_args[1]['json']['markdown']['content'])

    def test_notify_test_without_webhook_is_400(self):
        app, _ = build_app(webhook='')
        with TestClient(app) as c, mock.patch('ta.notify.requests.post') as post:
            r = c.post('/api/notify/test', auth=self.AUTH)
        self.assertEqual((r.status_code, r.json()['ok']), (400, False))
        post.assert_not_called()

    def test_notify_test_requires_login(self):
        app, _ = build_app()
        with TestClient(app) as c:
            self.assertEqual(c.post('/api/notify/test').status_code, 401)

    def test_manual_claim_busy_is_409(self):
        app, s = build_app()
        with TestClient(app) as c:
            s.last_result = {'status': 'busy'}
            r = c.post('/api/account/0/claim', auth=self.AUTH)
            self.assertEqual((r.status_code, r.json()['ok']), (409, False))
            s.last_result = {'status': 'claimed', 'balance': 1}
            r = c.post('/api/account/0/claim', auth=self.AUTH)
            self.assertEqual((r.status_code, r.json()['result']['status']), (200, 'claimed'))
            self.assertEqual(c.post('/api/account/9/claim', auth=self.AUTH).status_code, 404)

    def test_page_has_test_button(self):
        app, _ = build_app()
        with TestClient(app) as c:
            html = c.get('/', auth=self.AUTH).content
        self.assertIn(b'id="btnTestNotify"', html)
        self.assertIn(b'/api/notify/test', html)


if __name__ == '__main__':
    unittest.main()
