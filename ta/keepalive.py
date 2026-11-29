# 保活模块：teleagent-manager 实例 API（移植自 lib/keepalive.js v5）
# 每轮：官方心跳（refresh+heartbeat）→ instance/connect 换票（活跃信号）；
#       自愈：instance/list 发现 status=3(关机)/5(排队) → instance/start 拉起
# 鉴权：Cookie: operationToken=<JWT>
import time
import requests

MGR_BASE = 'https://agent.teleai.com.cn/teleagent-manager/v1'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/137.0.0.0'

STATUS_TEXT = {100: '运行中', 4: '运行中', 3: '已关机', 5: '排队中'}


class SessionInvalid(Exception):
    """401 / 会话失效 → 触发重登"""
    pass


class KeepAlive:
    def __init__(self, session, log):
        self.session = session          # AccountSession，提供 jwt getter / name
        self.log = log
        self.tag = f'KeepAlive:{session.name}'

    def _headers(self):
        return {
            'User-Agent': UA,
            'Content-Type': 'application/json',
            'Cookie': f'operationToken={self.session.jwt or ""}',
            'x-client-platform': 'web',
            'Referer': 'https://agent.teleai.com.cn/teleagent',
        }

    def _req(self, method, pathname, body=None, timeout=20):
        if not self.session.jwt:
            raise SessionInvalid('无会话凭据')
        url = MGR_BASE + pathname
        try:
            r = requests.request(method, url, json=body, headers=self._headers(), timeout=timeout)
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f'{pathname} 请求失败: {e.__class__.__name__}')
        if r.status_code == 401:
            raise SessionInvalid('会话已失效(401)')
        if r.status_code != 200:
            raise RuntimeError(f'{pathname} HTTP {r.status_code}')
        try:
            j = r.json()
        except Exception:
            raise RuntimeError(f'{pathname} 响应非 JSON')
        err = j.get('error')
        if err and err.get('code') not in (0, None):
            raise RuntimeError(err.get('message') or f"code={err.get('code')}")
        return j

    # ---------- 实例 ----------
    def list_instances(self):
        j = self._req('GET', '/instance/list')
        return j.get('data') or []

    def resolve_instance(self):
        lst = self.list_instances()
        if not lst:
            raise RuntimeError('账号名下没有实例')
        ins = None
        if self.session.instance_id:
            ins = next((x for x in lst if x.get('id') == self.session.instance_id), None)
        if not ins:
            ins = lst[0]
        self.session.instance_id = ins.get('id')
        self.session.instance_status = ins.get('status')
        self.session.instance_info = ins
        return ins

    def connect_ticket(self):
        c = self._req('POST', '/instance/connect', {'id': self.session.instance_id})
        d = c.get('data') or {}
        if not d.get('connectURL'):
            raise RuntimeError('connect 未返回 connectURL')
        return d['connectURL']

    def fresh_connect_url(self):
        if not self.session.instance_id:
            self.resolve_instance()
        return self.connect_ticket()

    def start_instance(self):
        r = self._req('POST', '/instance/start', {'id': self.session.instance_id})
        extra = ''
        d = r.get('data') or {}
        if isinstance(d, dict) and d.get('status') is not None:
            extra = f'（status={d["status"]}）'
        self.log.info(self.tag, f'instance/start 已受理{extra}')
        return d

    def wait_ready(self, max_ms=90000):
        t0 = time.time() * 1000
        while time.time() * 1000 - t0 < max_ms:
            try:
                ins = self.resolve_instance()
                if ins and ins.get('status') in (100, 4):
                    return True
            except Exception:
                pass
            time.sleep(6)
        return False

    def ensure_running(self, ins):
        st = ins.get('status')
        self.log.warn(self.tag, f'实例状态 {st}（{STATUS_TEXT.get(st, "非运行")}），调用 start 拉起…')
        self.session.notify('down', '云电脑掉线，正在自动拉起',
                            f'账号：{self.session.mask_phone()}\n实例：{self.session.instance_id}\n状态：{STATUS_TEXT.get(st, st)}')
        ok = False
        for i in range(3):
            if ok:
                break
            try:
                self.start_instance()
            except Exception as e:
                self.log.warn(self.tag, f'start 第 {i + 1} 次失败：{e}')
            ok = self.wait_ready(90000)
            if not ok:
                time.sleep(5)
        if not ok:
            raise RuntimeError('实例拉起超时')
        self.session.heal_count += 1
        self.log.info(self.tag, '🎉 实例已回到运行中（自愈完成）')
        self.session.notify('up', '云电脑已自动拉起',
                            f'账号：{self.session.mask_phone()}\n时间：{time.strftime("%Y-%m-%d %H:%M:%S")}')

    # ---------- 一轮 ticket 保活 ----------
    def ticket_round(self):
        ins = self.resolve_instance()
        if ins.get('status') not in (100, 4):
            if time.time() < self.session.restarting_until:
                self.log.info(self.tag, '平台重启进行中，等待恢复')
                return None
            self.ensure_running(ins)
        # 官方活跃信号，失败不阻断换票
        try:
            self.send_heartbeat()
        except Exception:
            pass
        # 换票（重试 3 次）
        url = None
        for i in range(3):
            try:
                url = self.connect_ticket()
                break
            except Exception as e:
                self.log.warn(self.tag, f'换票第 {i + 1} 次失败：{str(e)[:100]}')
                time.sleep(4)
        if not url:
            raise RuntimeError('换票失败')
        self.session.last_ticket_at = time.time()
        self.session.instance_status = 100
        self.session.cycles += 1
        self.session.last_error = ''
        return url

    # ---------- 电源操作 ----------
    def platform_restart(self):
        if not self.session.jwt:
            raise RuntimeError('无会话凭据（先登录）')
        if not self.session.instance_id:
            self.resolve_instance()
        self.log.warn(self.tag, f'调用平台重启接口（instance/restart，实例 {self.session.instance_id}）…')
        r = self._req('POST', '/instance/restart', {'id': self.session.instance_id})
        self.session.restarting_until = time.time() + 180  # 约 3 分钟重启窗口
        self.session.notify('restart', '云电脑平台重启已下发', f'实例：{self.session.instance_id}')
        return r.get('data')

    def platform_rebuild(self):
        if not self.session.jwt:
            raise RuntimeError('无会话凭据（先登录）')
        if not self.session.instance_id:
            self.resolve_instance()
        self.log.warn(self.tag, f'调用重置接口（instance/rebuild，实例 {self.session.instance_id}）…')
        r = self._req('POST', '/instance/rebuild', {'id': self.session.instance_id})
        self.session.restarting_until = time.time() + 300
        self.session.notify('rebuild', '云电脑重置已下发',
                            '注意：系统盘安装的软件与数据将被清除。')
        return r.get('data')

    def platform_cancel(self):
        if not self.session.jwt:
            raise RuntimeError('无会话凭据（先登录）')
        if not self.session.instance_id:
            self.resolve_instance()
        r = self._req('POST', '/instance/cancel', {'id': self.session.instance_id})
        self.log.warn(self.tag, '取消排队已受理')
        return r.get('data')

    # ---------- 心跳（refresh/heartbeat 官方活跃信号） ----------
    def send_heartbeat(self):
        if not self.session.jwt or not self.session.instance_id:
            return {'ok': False, 'skipped': True}
        results = {}
        for ep in ('refresh', 'heartbeat'):
            try:
                self._req('POST', f'/instance/{ep}', {'id': self.session.instance_id})
                results[ep] = 'ok'
            except Exception as e:
                results[ep] = str(e)[:60]
        self.session.heartbeat_count += 1
        return {'ok': True, 'results': results}

    # ---------- 服务状态 ----------
    def poll_service_status(self):
        try:
            r = self._req('GET', '/service/status')
            self.session.service_status = {'ok': True, 'at': time.time(), 'data': r.get('data') or r}
        except Exception as e:
            self.session.service_status = {'ok': False, 'at': time.time(), 'error': str(e)[:100]}
        return self.session.service_status
