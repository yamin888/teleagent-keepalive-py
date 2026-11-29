# 通知模块：企业微信 webhook（移植自 lib/notify.js，带冷却）
import time
import requests


class Notifier:
    def __init__(self, cfg_notify: dict, log):
        self.enabled = bool(cfg_notify.get('enabled'))
        self.webhook = cfg_notify.get('wecom_webhook') or ''
        self.cooldown = int(cfg_notify.get('cooldown_min', 30)) * 60
        self.log = log
        self.last_at = {}  # kind -> ts

    def configure(self, cfg_notify: dict):
        """面板在线修改通知配置后热生效"""
        self.enabled = bool(cfg_notify.get('enabled'))
        self.webhook = cfg_notify.get('wecom_webhook') or ''
        self.cooldown = int(cfg_notify.get('cooldown_min', 30)) * 60

    def event(self, kind: str, title: str, detail: str = '', cooldown_override=None):
        if not self.enabled or not self.webhook:
            return
        now = time.time()
        cd = cooldown_override if cooldown_override is not None else self.cooldown
        if now - self.last_at.get(kind, 0) < cd:
            return
        self.last_at[kind] = now
        content = f'**{title}**\n{detail}'
        try:
            requests.post(self.webhook, json={'msgtype': 'markdown', 'markdown': {'content': content}},
                          timeout=10)
            self.log.info('Notify', f'通知已发送：{title}')
        except Exception as e:
            self.log.warn('Notify', f'通知发送失败：{e}')
