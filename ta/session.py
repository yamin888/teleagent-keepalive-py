# 账号会话：登录态管理 + 保活循环 + 积分调度（每账号一个线程）
# 循环节奏：10s 一拍；保活按 refresh_sec；积分按 claim_time 每日一次 + 启动补跑
import json
import os
import re
import threading
import time

from .login import TeleLogin, LoginError, parse_jwt_exp
from .keepalive import KeepAlive, SessionInvalid, STATUS_TEXT
from .points import PointsApi


def mask_phone(acc: str) -> str:
    acc = acc or ''
    if re.fullmatch(r'\d{11}', acc):
        return acc[:3] + '****' + acc[7:]
    return (acc[:2] + '***' + acc[-1:]) if len(acc) > 4 else acc


def today() -> str:
    return time.strftime('%Y-%m-%d')


class AccountSession:
    def __init__(self, cfg: dict, log, notifier, state: dict, save_state_fn):
        self.cfg = cfg
        # 登录名：login_name 优先（实测部分账号需用用户名而非手机号登录），回退 phone
        self.login_name = str(cfg.get('login_name') or cfg.get('phone') or '').strip()
        self.name = cfg.get('name') or mask_phone(cfg.get('phone', '')) or self.login_name
        self.phone = str(cfg.get('phone') or '').strip()
        self.password = str(cfg.get('password') or '')
        self.refresh_sec = max(60, int(cfg.get('refresh_sec', 300)))
        self.claim_time = cfg.get('claim_time') or '08:05'
        self.auto_relogin = cfg.get('auto_relogin', True)
        self.relogin_days = int(cfg.get('relogin_days', 7))
        self.catchup_on_start = bool(cfg.get('catchup_on_start', True))
        # 电源管理：定时重启计划 {enabled, mode: daily|weekly, time: HH:MM, weekday: 0-6(0=周日)}
        rp = dict(cfg.get('restart_plan') or {})
        self.restart_plan = {
            'enabled': bool(rp.get('enabled', False)),
            'mode': rp.get('mode') or 'daily',
            'time': rp.get('time') or '04:30',
            'weekday': int(rp.get('weekday', 0)),
        }
        self.claiming = False

        self.log = log
        self.notifier = notifier
        self.state = state  # 共享 state dict 里的本账号子 dict（last_claim_date 等）
        self.save_state_fn = save_state_fn

        # 登录态
        self.jwt = None
        self.jwt_exp = None
        self.last_login_fail_at = 0
        self.force_relogin = False

        # 保活状态
        self.instance_id = None
        self.instance_status = None
        self.instance_info = None
        self.state_text = 'off'  # off/starting/online/healing/error
        self.last_ticket_at = None
        self.last_error = ''
        self.cycles = 0
        self.heal_count = 0
        self.heartbeat_count = 0
        self.service_status = None
        self.restarting_until = 0

        # 积分
        self.points_snap = {'balance': None, 'plan': None, 'updated_at': None, 'error': None}
        self.last_result = None

        self.stop_event = threading.Event()
        self.thread = None
        self.started_at = time.time()
        self.last_login_at = 0

        # 启动时加载落盘的登录态（避免每次重启都重新登录消耗次数）
        try:
            if os.path.exists(self.jwt_path()):
                with open(self.jwt_path(), encoding='utf-8') as f:
                    saved = f.read().strip().split('\n')[0].strip()
                if saved:
                    self.jwt = saved
                    self.jwt_exp = parse_jwt_exp(saved)
                    self.last_login_at = time.time()
                    exp_text = (time.strftime('%Y-%m-%d', time.localtime(self.jwt_exp))
                                if self.jwt_exp else '不透明令牌')
                    self.log.info(f'Auth:{self.name}', f'已加载落盘登录态（过期 {exp_text}），跳过登录')
        except Exception as e:
            self.log.debug(f'Auth:{self.name}', f'落盘登录态加载失败: {e}')

        self.login = TeleLogin(log, tag=f'Login:{self.name}')
        self.ka = KeepAlive(self, log)
        self.api = PointsApi(self, log)

    # ---------- 通知 ----------
    def notify(self, kind, title, detail=''):
        self.notifier.event(kind, title, detail)

    def mask_phone_(self):
        return mask_phone(self.phone)

    # 面板/keepalive 调这个
    def mask_phone(self):
        return mask_phone(self.phone)

    # ---------- 登录 ----------
    def jwt_path(self):
        base = re.sub(r'[^0-9A-Za-z_]', '', self.login_name) or self.name
        return os.path.join(self.cfg.get('_data_dir') or 'data', f'jwt_{base}.txt')

    def do_login(self, reason: str):
        r = self.login.login_by_password(self.login_name, self.password)
        self.jwt = r['operationToken']
        self.jwt_exp = parse_jwt_exp(self.jwt)  # 新版 operationToken 非 JWT → None（不透明令牌）
        self.last_login_at = time.time()
        self.force_relogin = False
        self.last_login_fail_at = 0
        self.last_error = ''
        exp_text = time.strftime('%Y-%m-%d', time.localtime(self.jwt_exp)) if self.jwt_exp else '不透明令牌（无过期信息）'
        self.log.info(f'Auth:{self.name}', f'登录成功（{reason}），过期 {exp_text}')
        try:
            with open(self.jwt_path(), 'w', encoding='utf-8') as f:
                f.write(self.jwt + '\n')
        except Exception as e:
            self.log.warn(f'Auth:{self.name}', f'JWT 落盘失败: {e}')
        return True

    def days_left(self):
        if not self.jwt_exp:
            return None  # 不透明令牌，无过期信息
        return (self.jwt_exp - time.time()) / 86400

    def ensure_fresh(self):
        """无凭据 / 快过期(JWT) / 401 或超 24h(不透明令牌) → 重登；失败 60s 退避"""
        if not self.password:
            raise LoginError('config 里未配置该账号密码')
        now = time.time()
        need = False
        reason = ''
        if self.force_relogin:
            need, reason = True, '会话失效'
        elif not self.jwt:
            need, reason = True, '无凭据'
        elif self.jwt_exp and self.days_left() < self.relogin_days:
            need, reason = True, 'JWT 即将过期'
        elif self.jwt_exp is None and now - getattr(self, 'last_login_at', 0) > 86400:
            need, reason = True, '不透明令牌定期刷新'
        if not need:
            return False
        if now - self.last_login_fail_at < 60:
            return False
        try:
            self.do_login(reason)
            return True
        except Exception as e:
            self.last_login_fail_at = now
            self.last_error = str(e)
            self.log.error(f'Auth:{self.name}', f'登录失败: {e}')
            self.notify('login-fail', '账号登录失败', f'账号：{self.mask_phone()}\n原因：{e}')
            return False

    # ---------- 保活一轮 ----------
    def keepalive_round(self, source=''):
        self.state_text = 'starting'
        try:
            url = self.ka.ticket_round()
            if url:
                self.state_text = 'online'
                if self.cycles == 1 or self.cycles % 12 == 0:
                    self.log.info(f'KeepAlive:{self.name}',
                                  f'保活中（第 {self.cycles} 轮换票，实例{STATUS_TEXT.get(self.instance_status, self.instance_status)}）')
        except SessionInvalid as e:
            self.state_text = 'error'
            self.last_error = str(e)
            self.log.warn(f'KeepAlive:{self.name}', f'{e}，下轮重登')
            self.force_relogin = True
        except Exception as e:
            self.state_text = 'error'
            self.last_error = str(e)[:120]
            self.log.warn(f'KeepAlive:{self.name}', f'本轮保活失败：{str(e)[:120]}')
        # 每 10 轮顺带查一次服务状态
        if self.cycles and self.cycles % 10 == 0:
            try:
                self.ka.poll_service_status()
            except Exception:
                pass

    # ---------- 积分 ----------
    def maybe_claim(self, force=False, catchup=False):
        st = self.state
        t = today()
        if st.get('last_claim_date') == t and not force:
            return
        if force or catchup:
            due = True
        else:
            hh, mm = (self.claim_time or '08:05').split(':')[:2]
            lt = time.localtime()
            due = (int(hh), int(mm)) <= (lt.tm_hour, lt.tm_min)
        if not due:
            return
        # 同一天失败后 30 分钟退避
        if st.get('last_attempt_date') == t and not force:
            last_fail = st.get('last_fail_at', 0)
            if last_fail and time.time() - last_fail < 1800:
                return
        self.claiming = True
        try:
            r = self.api.claim_via_api()
            self.last_result = {**r, 'at': time.time()}
            if r['status'] in ('claimed', 'already_claimed'):
                st['last_claim_date'] = t
                self.log.info(f'Claim:{self.name}', f"结果：{r['status']}，余额 {r.get('balance')}")
                if r['status'] == 'claimed':
                    self.notify('claim', '积分已领取', f"今日 +100 积分\n余额：{r.get('balance') or '未知'}", 60)
            st['last_attempt_date'] = t
            st.pop('last_fail_at', None)
            self.save_state_fn()
        except Exception as e:
            st['last_attempt_date'] = t
            st['last_fail_at'] = time.time()
            self.last_result = {'status': 'error', 'error': str(e), 'at': time.time()}
            self.log.error(f'Claim:{self.name}', f'领取异常: {e}')
            self.notify('claim-fail', '积分领取异常', f'原因：{e}', 60)
        finally:
            self.claiming = False
            # 领取记录（最近 5 条）
            try:
                hist = st.setdefault('claim_history', [])
                hist.insert(0, {'at': time.time(), 'status': (self.last_result or {}).get('status'),
                                'balance': (self.last_result or {}).get('balance'),
                                'error': (self.last_result or {}).get('error')})
                del hist[5:]
            except Exception:
                pass

    # ---------- 电源：定时重启计划 ----------
    def update_plan(self, plan: dict):
        self.restart_plan = {
            'enabled': bool(plan.get('enabled', False)),
            'mode': plan.get('mode') if plan.get('mode') in ('daily', 'weekly') else 'daily',
            'time': str(plan.get('time') or '04:30'),
            'weekday': int(plan.get('weekday', 0)),
        }
        self.cfg['restart_plan'] = dict(self.restart_plan)
        self.log.info(f'Power:{self.name}',
                      f"重启计划已更新：{'启用' if self.restart_plan['enabled'] else '关闭'}，"
                      f"{'每周' + '日一二三四五六'[self.restart_plan['weekday']] if self.restart_plan['mode'] == 'weekly' else '每日'} "
                      f"{self.restart_plan['time']}")

    def _check_restart_plan(self):
        """每拍检查定时重启：到点且当日未执行 → instance/restart（领取中/重启窗口内跳过）"""
        rp = self.restart_plan
        if not rp.get('enabled') or not self.jwt or self.claiming:
            return
        if time.time() < self.restarting_until:
            return
        try:
            hh, mm = str(rp.get('time') or '04:30').split(':')[:2]
            lt = time.localtime()
            if (int(hh), int(mm)) != (lt.tm_hour, lt.tm_min):
                return
            if rp.get('mode') == 'weekly' and lt.tm_wday != int(rp.get('weekday', 0)):
                return
            if self.state.get('last_restart_date') == today():
                return
            self.state['last_restart_date'] = today()
            self.save_state_fn()
            self.log.info(f'Power:{self.name}', '定时重启计划触发')
            self.ka.platform_restart()
        except Exception as e:
            self.log.warn(f'Power:{self.name}', f'定时重启失败: {e}')

    # ---------- 主循环 ----------
    def run(self):
        tag = f'Worker:{self.name}'
        self.state_text = 'starting'
        self.log.info(tag, '账号线程启动')
        last_ka = 0
        last_points_poll = 0
        poll_min = 10
        catchup_done = False
        claimed_today_marked = False
        while not self.stop_event.is_set():
            try:
                # 1. 登录态
                self.ensure_fresh()
                # 2. 保活（refresh_sec 节奏）
                if self.jwt and time.time() - last_ka >= self.refresh_sec:
                    last_ka = time.time()
                    self.keepalive_round()
                # 3. 积分：启动补跑（catchup_on_start）+ 每日 claim_time
                if self.jwt and not catchup_done:
                    catchup_done = True
                    if self.catchup_on_start:
                        self.maybe_claim(catchup=True)
                if self.jwt:
                    hh, mm = (self.claim_time or '08:05').split(':')[:2]
                    now_lt = time.localtime()
                    if (int(hh), int(mm)) == (now_lt.tm_hour, now_lt.tm_min) and not claimed_today_marked:
                        self.maybe_claim()
                        claimed_today_marked = True
                    elif (int(hh), int(mm)) != (now_lt.tm_hour, now_lt.tm_min):
                        claimed_today_marked = False
                # 4. 积分状态轮询（兼作账号活动信号）
                if self.jwt and time.time() - last_points_poll >= poll_min * 60:
                    last_points_poll = time.time()
                    self.api.refresh_points()
                # 5. 定时重启计划
                self._check_restart_plan()
            except Exception as e:
                self.log.error(tag, f'循环异常: {e}')
            self.stop_event.wait(10)
        self.state_text = 'stopped'
        self.log.info(tag, '账号线程退出')

    def start(self, delay=0):
        if delay:
            self.stop_event.wait(delay)
        self.thread = threading.Thread(target=self.run, name=f'ta-{self.name}', daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()

    # ---------- 面板状态 ----------
    def status(self):
        pl = self.points_snap or {}
        dl = self.days_left()
        return {
            'name': self.name,
            'login_name': self.login_name,
            'phone_masked': mask_phone(self.phone),
            'ok': bool(self.jwt),
            'days_left': round(dl, 1) if dl is not None else None,
            'expires_text': (time.strftime('%Y-%m-%d', time.localtime(self.jwt_exp)) if self.jwt_exp
                             else ('有效' if self.jwt else None)),
            'state': self.state_text,
            'instance_id': self.instance_id,
            'instance_status': self.instance_status,
            'instance_status_text': STATUS_TEXT.get(self.instance_status) if self.instance_status else None,
            'instance_info': self.instance_info,
            'refresh_sec': self.refresh_sec,
            'last_ticket_text': self._ago(self.last_ticket_at),
            'cycles': self.cycles,
            'healed': self.heal_count,
            'heartbeats': self.heartbeat_count,
            'last_error': self.last_error or None,
            'balance': pl.get('balance'),
            'plan': pl.get('plan'),
            'points_updated_text': self._ago(pl.get('updated_at')),
            'points_error': pl.get('error'),
            'last_claim_date': self.state.get('last_claim_date'),
            'claim_time': self.claim_time,
            'last_result': self.last_result,
            'claim_history': (self.state.get('claim_history') or [])[:5],
            'restart_plan': dict(self.restart_plan),
            'last_restart_date': self.state.get('last_restart_date'),
            'claiming': self.claiming,
        }

    @staticmethod
    def _ago(ts):
        if not ts:
            return None
        s = int(time.time() - ts)
        if s < 60:
            return f'{s} 秒前'
        if s < 3600:
            return f'{s // 60} 分钟前'
        return f'{s // 3600} 小时前'
