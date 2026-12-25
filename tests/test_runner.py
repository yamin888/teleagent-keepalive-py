# runner：全局 points 配置下发给各账号；面板加账号不再写死领取时间
import os
import tempfile
import unittest
from unittest import mock

import yaml

from helpers import Log, SpyNotifier
from ta.runner import Runner


def cfg(accounts, points=None):
    d = tempfile.mkdtemp()
    return {'accounts': accounts, '_data_dir': d, '_file': os.path.join(d, 'config.yaml'),
            'points': points if points is not None else {'claim_time': '09:00'}, 'stagger_sec': 5}


class RunnerTest(unittest.TestCase):
    def test_sessions_share_global_points_config(self):
        c = cfg([{'login_name': 'a', 'password': 'x'}, {'login_name': 'b', 'password': 'x', 'claim_time': '07:00'}])
        sessions = Runner(c, Log(), SpyNotifier()).build()
        self.assertTrue(all(s._gpoints is c['points'] for s in sessions))
        self.assertEqual([s.claim_time for s in sessions], ['09:00', '07:00'])
        c['points']['claim_time'] = '10:00'  # 面板保存（原地更新）
        self.assertEqual(sessions[0].claim_time, '10:00')

    def test_add_account_writes_claim_time_only_when_given(self):
        for give, expected in ((False, None), (True, '09:30')):
            c = cfg([{'login_name': 'a', 'password': 'x'}])
            with mock.patch('ta.runner.AccountSession') as cls:
                acc = {'login_name': f'u{int(give)}', 'password': 'x'}
                if give:
                    acc['claim_time'] = '09:30'
                Runner(c, Log(), SpyNotifier()).add_account(acc)
            with open(c['_file'], encoding='utf-8') as f:
                self.assertEqual(yaml.safe_load(f)['accounts'][-1].get('claim_time'), expected)
            self.assertIs(cls.call_args[0][0]['_points'], c['points'])


if __name__ == '__main__':
    unittest.main()
