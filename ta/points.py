# 平台 API（只读 + 每日积分领取）：userCenter / checkDayTask / checkTask（移植自 lib/api.js + scheduler.js）
import time
import requests

UA_DASH = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) TeleAgentDashboard/1.0'
API_BASE = 'https://agent.teleai.com.cn/superCowork/sapi'


class PointsApi:
    def __init__(self, session, log):
        self.session = session
        self.log = log
        self.tag = f'Points:{session.name}'

    def _req(self, pathname, timeout=12):
        if not self.session.jwt:
            raise RuntimeError('无会话凭据')
        url = API_BASE + pathname
        r = requests.get(url, headers={
            'User-Agent': UA_DASH,
            'Accept': 'application/json, text/plain, */*',
            'Origin': 'https://agent.teleai.com.cn',
            'Referer': 'https://agent.teleai.com.cn/teleagent',
            'Cookie': f'operationToken={self.session.jwt}',
        }, timeout=timeout)
        if r.status_code == 401:
            raise RuntimeError('会话已失效(401)')
        if r.status_code != 200:
            raise RuntimeError(f'HTTP {r.status_code}')
        return r.json()

    def refresh_points(self):
        try:
            uc = self._req('/user/portal/companyStore/userCenter')
            d = (uc or {}).get('data') or {}
            self.session.points_snap = {
                'balance': d.get('current_points_balance'),
                'plan': d.get('plan_display_name'),
                'updated_at': time.time(),
                'error': None,
            }
            self.log.info(self.tag, f"积分状态已刷新：余额 {self.session.points_snap['balance']}")
            return {'ok': True, **self.session.points_snap}
        except Exception as e:
            self.session.points_snap = {'balance': None, 'plan': None,
                                        'updated_at': time.time(), 'error': str(e)}
            self.log.warn(self.tag, f'刷新失败: {e}')
            return {'ok': False, 'error': str(e)}

    def day_task_raw(self):
        return self._req('/user/portal/companyStore/v3/checkDayTask?theme=light')

    def claim_daily_login(self):
        return self._req('/user/portal/companyStore/checkTask?type=daily_login')

    @staticmethod
    def _task_completed(dt):
        """今日每日积分是否已领，两个信号任一为真即已领：
        daily_task.claimed_today（官方客户端判定「今日已领」的依据）或 activity_data 里的 completed"""
        try:
            data = (dt or {}).get('data') or {}
            if (data.get('daily_task') or {}).get('claimed_today') is True:
                return True
            acts = data.get('activity_data') or []
            for a in acts:
                if 'checkTask' in (a.get('jump_url') or '') and a.get('action_status') == 'completed':
                    return True
        except Exception:
            pass
        return False

    def claim_via_api(self):
        # 1. 查状态（幂等）
        try:
            if self._task_completed(self.day_task_raw()):
                self.refresh_points()
                return {'status': 'already_claimed',
                        'balance': (self.session.points_snap or {}).get('balance')}
        except Exception as e:
            self.log.warn(self.tag, f'查任务状态失败（{e}），直接尝试领取')
        # 2. 领取
        r = self.claim_daily_login()
        if r and (r.get('code') in (200, 0)):
            self.refresh_points()
            return {'status': 'claimed', 'balance': (self.session.points_snap or {}).get('balance'),
                    'detail': r.get('data')}
        # 3. 领后复核（服务端可能已领过但返回非成功码）
        try:
            if self._task_completed(self.day_task_raw()):
                return {'status': 'already_claimed',
                        'balance': (self.session.points_snap or {}).get('balance')}
        except Exception:
            pass
        raise RuntimeError(f'领取接口返回非成功（{str(r)[:120]}）')
