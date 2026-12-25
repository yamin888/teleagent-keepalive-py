# 通知模块：企业微信 webhook（移植自 lib/notify.js，带冷却）
import threading
import time
import requests


class Notifier:
    # 发送失败后的短退避：一次网络抖动不吞掉后续告警，也不连环重打 webhook
    FAIL_RETRY_SEC = 300

    def __init__(self, cfg_notify: dict, log):
        self.log = log
        self.last_at = {}  # key -> 最近一次发送成功的时间
        self.fail_at = {}  # key -> 最近一次发送失败的时间
        self._inflight = set()  # 正在发送中的 key（同一事件并发只放行一个）
        self._lock = threading.Lock()
        self.configure(cfg_notify)

    def configure(self, cfg_notify: dict):
        """面板在线修改通知配置后热生效"""
        self.enabled = bool(cfg_notify.get('enabled'))
        self.webhook = cfg_notify.get('wecom_webhook') or ''
        try:
            cd_min = int(cfg_notify.get('cooldown_min', 30))
        except (TypeError, ValueError):
            cd_min = 30
        self.cooldown = max(0, cd_min) * 60

    def send(self, title, detail='', webhook=None):
        """直接发一条（不计冷却）；返回 (ok, error)"""
        url = webhook or self.webhook
        if not url:
            return False, '未配置 webhook'
        content = f'**{title}**\n{detail}'
        try:
            r = requests.post(url, json={'msgtype': 'markdown', 'markdown': {'content': content}},
                              timeout=10)
            if r.status_code != 200:
                return False, f'HTTP {r.status_code}'
            try:
                j = r.json()
            except Exception:
                j = None  # 非 JSON 的中转服务：HTTP 200 即视为成功
            if isinstance(j, dict) and j.get('errcode') not in (None, 0):
                return False, f"errcode={j.get('errcode')} {j.get('errmsg') or ''}".strip()
            return True, None
        except Exception as e:
            return False, str(e)

    def event(self, kind: str, title: str, detail: str = '', cooldown_override=None):
        """按事件去重后发送。cooldown_override 是该事件自身的冷却下限（秒），显式传 0 = 不冷却"""
        if not self.enabled or not self.webhook:
            return
        # 冷却口径：配置的 cooldown_min 是下限，事件自身可以要求更长；调用点不能绕开面板配置
        own = cooldown_override or 0
        cd = 0 if cooldown_override == 0 else max(self.cooldown, own)
        now = time.time()
        with self._lock:
            last_ok = self.last_at.get(kind)
            if last_ok and now - last_ok < cd:
                return
            last_fail = self.fail_at.get(kind)
            if last_fail and now - last_fail < self.FAIL_RETRY_SEC:
                return
            if kind in self._inflight:
                return
            self._inflight.add(kind)
        try:
            ok, err = self.send(title, detail)
            with self._lock:
                if ok:
                    self.last_at[kind] = time.time()
                    self.fail_at.pop(kind, None)
                else:
                    self.fail_at[kind] = time.time()
        finally:
            with self._lock:
                self._inflight.discard(kind)
        if ok:
            self.log.info('Notify', f'通知已发送：{title}')
        else:
            self.log.warn('Notify', f'通知发送失败：{err}')
