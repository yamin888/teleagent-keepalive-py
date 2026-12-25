# 测试公共件：不登录、不联网的 AccountSession / 日志桩 / 通知桩 / 时间冻结
import tempfile
from datetime import datetime
from unittest import mock

from ta.clock import BJ_TZ
from ta.session import AccountSession

WEBHOOK = 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=test'


def bj(day, hh, mm=0, ss=0):
    """北京时间 datetime；day = 'YYYY-MM-DD'"""
    y, m, d = (int(x) for x in day.split('-'))
    return datetime(y, m, d, hh, mm, ss, tzinfo=BJ_TZ)


class Log:
    """记录型日志桩：lines = [(level, tag, msg)]"""

    def __init__(self):
        self.lines = []

    def debug(self, tag, msg): self.lines.append(('DEBUG', tag, msg))
    def info(self, tag, msg): self.lines.append(('INFO', tag, msg))
    def warn(self, tag, msg): self.lines.append(('WARN', tag, msg))
    def error(self, tag, msg): self.lines.append(('ERROR', tag, msg))

    def has(self, level, part=''):
        return any(lvl == level and part in msg for lvl, _, msg in self.lines)


class SpyNotifier:
    """记录 (kind, title, detail, cooldown_override) 的通知桩；raise_with 不为空则抛出"""

    def __init__(self, raise_with=None):
        self.calls = []
        self.raise_with = raise_with

    def event(self, kind, title, detail='', cooldown_override=None):
        self.calls.append((kind, title, detail, cooldown_override))
        if self.raise_with:
            raise self.raise_with

    def kinds(self):
        return [k.split(':')[0] for k, *_ in self.calls]


def ok_post(errcode=0, errmsg=''):
    """企微 webhook 的成功应答"""
    m = mock.Mock()
    m.status_code = 200
    m.json.return_value = {'errcode': errcode, 'errmsg': errmsg}
    return m


def recording_post(posts, reply=None):
    """替换 requests.post：记录企微 markdown 正文，按 reply() 应答（默认 errcode=0）"""
    def post(url, json=None, timeout=None):
        posts.append(json['markdown']['content'])
        return reply() if reply else ok_post()
    return post


def make_session(notifier=None, state=None, acc=None, points=None):
    """返回 (session, log, saved, gpoints)。saved 记录 save_state_fn 调用；gpoints 是全局 points 配置"""
    log, saved = Log(), []
    gpoints = dict(points or {})
    cfg = {'login_name': 'user001', 'password': 'x', '_data_dir': tempfile.mkdtemp(), '_points': gpoints}
    cfg.update(acc or {})
    s = AccountSession(cfg, log, notifier if notifier is not None else SpyNotifier(),
                       state if state is not None else {}, lambda: saved.append(True))
    s.jwt = 'token'
    return s, log, saved, gpoints


def stub_claim(s, result=None, error=None):
    """把领取接口换成固定结果 / 固定异常，返回调用计数列表"""
    calls = []

    def claim_via_api():
        calls.append(1)
        if error:
            raise error
        return result
    s.api.claim_via_api = claim_via_api
    return calls


def freeze(now):
    """把账号线程看到的「现在」固定在北京时间 now"""
    return mock.patch('ta.session.bj_now', return_value=now)
