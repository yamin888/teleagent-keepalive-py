# 多账号 runner：按配置创建 AccountSession，错峰启动，统一生命周期
import os
import subprocess
import threading

from .session import AccountSession


class Runner:
    def __init__(self, cfg, log, notifier):
        self.cfg = cfg
        self.log = log
        self.notifier = notifier
        self.sessions = []
        self.state_lock = threading.Lock()
        self._state = self._load_state()
        self.stagger_sec = max(5, int(cfg.get('stagger_sec', 20)))

    # ---------- state 持久化（data/state.json：last_claim_date 等） ----------
    def _state_path(self):
        import os
        return os.path.join(self.cfg.get('_data_dir') or 'data', 'state.json')

    def _load_state(self):
        import os
        try:
            with open(self._state_path(), 'r', encoding='utf-8') as f:
                return __import__('json').load(f)
        except Exception:
            return {}

    def save_state(self):
        with self.state_lock:
            import os, json
            try:
                tmp = self._state_path() + '.tmp'
                with open(tmp, 'w', encoding='utf-8') as f:
                    json.dump(self._state, f, ensure_ascii=False, indent=2)
                os.replace(tmp, self._state_path())
            except Exception as e:
                self.log.warn('Runner', f'state 落盘失败: {e}')

    # ---------- 构建/启动 ----------
    def build(self):
        self.sessions = []
        for i, acc in enumerate(self.cfg.get('accounts') or []):
            if acc.get('enabled') is False:
                self.log.info('Runner', f"账号 {acc.get('phone', i)} 已禁用，跳过")
                continue
            # 状态键统一用登录名（与面板 add_account 一致）
            key = str(acc.get('login_name') or acc.get('phone') or i)
            sub = self._state.setdefault(key, {})
            # _points：全局 points 配置的引用（claim_time / catchup_on_start / poll_minutes 的默认值）
            s = AccountSession({**acc, '_data_dir': self.cfg.get('_data_dir'),
                                '_points': self.cfg.setdefault('points', {})},
                               self.log, self.notifier, sub, self.save_state)
            self.sessions.append(s)
        if not self.sessions:
            raise RuntimeError('config.yaml 里没有可用账号（accounts 为空或全部禁用）')
        return self.sessions

    def start_all(self):
        for i, s in enumerate(self.sessions):
            if i == 0:
                s.start(delay=0)
            else:
                # 错峰：后续账号延迟 stagger_sec 启动，避免同 IP 同时登录触发风控
                t = threading.Timer(self.stagger_sec * i, s.start)
                t.daemon = True
                t.start()
                self.log.info('Runner', f'账号 {s.mask_phone()} 将在 {self.stagger_sec * i}s 后错峰启动')

    def stop_all(self):
        for s in self.sessions:
            s.stop()

    # ---------- 面板热增删账号 ----------
    def add_account(self, acc: dict):
        """新增账号：写回 config.yaml + 立即启动账号线程（登录异步进行，状态见面板）"""
        import os
        import yaml
        login_name = str(acc.get('login_name') or acc.get('phone') or '').strip()
        if not login_name or not str(acc.get('password') or '').strip():
            raise ValueError('登录名（或手机号）和密码必填')
        for s in self.sessions:
            if s.login_name == login_name:
                raise ValueError(f'账号 {login_name} 已存在')
        entry = {
            'phone': str(acc.get('phone') or '').strip(),
            'login_name': login_name,
            'password': str(acc.get('password')).strip(),
            'enabled': True,
            'refresh_sec': max(60, int(acc.get('refresh_sec') or 300)),
        }
        # 领取时间留空 = 跟随全局默认（不再写死 08:05，否则全局配置对它不生效）
        if str(acc.get('claim_time') or '').strip():
            entry['claim_time'] = str(acc['claim_time']).strip()
        if str(acc.get('name') or '').strip():
            entry['name'] = str(acc['name']).strip()
        fp = self.cfg.get('_file')
        raw = {}
        if os.path.exists(fp):
            with open(fp, 'r', encoding='utf-8') as f:
                raw = yaml.safe_load(f) or {}
        raw.setdefault('accounts', []).append(entry)
        tmp = fp + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp, fp)
        self.cfg.setdefault('accounts', []).append(entry)
        key = login_name
        sub = self._state.setdefault(key, {})
        s = AccountSession({**entry, '_data_dir': self.cfg.get('_data_dir'),
                            '_points': self.cfg.setdefault('points', {})},
                           self.log, self.notifier, sub, self.save_state)
        self.sessions.append(s)
        s.start(0)
        self.log.info('Runner', f'账号 {s.mask_phone()}（{login_name}）已添加并启动')
        return s

    def remove_account(self, idx: int):
        """移除账号：停线程 + 从 config.yaml 删除"""
        import os
        import yaml
        s = self.find(idx)
        if not s:
            raise ValueError('账号不存在')
        if len(self.sessions) <= 1:
            raise ValueError('至少保留一个账号')
        fp = self.cfg.get('_file')
        raw = {}
        if os.path.exists(fp):
            with open(fp, 'r', encoding='utf-8') as f:
                raw = yaml.safe_load(f) or {}
        raw['accounts'] = [a for a in (raw.get('accounts') or [])
                           if str(a.get('login_name') or a.get('phone') or '').strip() != s.login_name]
        tmp = fp + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp, fp)
        self.cfg['accounts'] = raw['accounts']
        self.sessions.remove(s)
        s.stop()
        self.log.info('Runner', f'账号 {s.mask_phone()}（{s.login_name}）已移除')
        return s.name

    # ---------- 配置读写（面板在线改） ----------
    def write_config(self):
        """把内存里的 cfg 写回 config.yaml（去掉内部键）"""
        import copy
        import os
        import yaml
        fp = self.cfg.get('_file')
        dump = {k: v for k, v in self.cfg.items() if not k.startswith('_')}
        tmp = fp + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            yaml.safe_dump(dump, f, allow_unicode=True, sort_keys=False)
        os.replace(tmp, fp)

    def update_account_plan(self, idx: int, plan: dict):
        s = self.find(idx)
        if not s:
            raise ValueError('账号不存在')
        s.update_plan(plan)
        self.write_config()
        return s.name

    # ---------- 开机自启（Windows 计划任务；保活项目必须持续运行，默认启用） ----------
    TASK_NAME = 'TeleAgentKeepalive'

    def autostart_status(self):
        if os.name != 'nt':
            return {'supported': False, 'enabled': False}
        try:
            r = subprocess.run(['schtasks', '/query', '/tn', self.TASK_NAME],
                               capture_output=True, text=True, timeout=15,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            return {'supported': True, 'enabled': r.returncode == 0}
        except Exception:
            return {'supported': True, 'enabled': False}

    def set_autostart(self, enabled: bool):
        if os.name != 'nt':
            raise ValueError('开机自启仅支持 Windows（Linux/Docker 请用 systemd/restart: unless-stopped）')
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        if enabled:
            script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                  'start-py.ps1')
            cmd = (f'powershell -WindowStyle Hidden -ExecutionPolicy Bypass '
                   f'-File "{script}"')
            r = subprocess.run(['schtasks', '/create', '/tn', self.TASK_NAME, '/sc', 'onlogon',
                                '/tr', cmd, '/f'],
                               capture_output=True, text=True, timeout=20, creationflags=flags)
            if r.returncode != 0:
                raise ValueError('注册计划任务失败：' + (r.stderr or r.stdout or '').strip()[:120])
            self.log.info('Runner', '开机自启已开启（计划任务 TeleAgentKeepalive）')
        else:
            r = subprocess.run(['schtasks', '/delete', '/tn', self.TASK_NAME, '/f'],
                               capture_output=True, text=True, timeout=20, creationflags=flags)
            if r.returncode != 0:
                raise ValueError('删除计划任务失败：' + (r.stderr or r.stdout or '').strip()[:120])
            self.log.info('Runner', '开机自启已关闭')

    def update_global(self, patch: dict):
        """更新全局配置：panel/points/notify/stagger_sec，写回并热生效"""
        with self.state_lock:
            if 'stagger_sec' in patch:
                self.cfg['stagger_sec'] = max(5, int(patch['stagger_sec']))
            for key in ('points', 'notify'):
                if key in patch and isinstance(patch[key], dict):
                    tgt = self.cfg.setdefault(key, {})
                    for k, v in patch[key].items():
                        if v is not None:
                            tgt[k] = v
            if 'panel' in patch and isinstance(patch['panel'], dict):
                tgt = self.cfg.setdefault('panel', {})
                for k, v in patch['panel'].items():
                    if v:  # 密码留空 = 不修改
                        tgt[k] = v
            self.notifier.configure(self.cfg.get('notify') or {})
            if 'autostart' in patch:
                self.set_autostart(bool(patch['autostart']))
            self.write_config()
        self.log.info('Runner', '全局配置已更新并写回')
        return True

    def status(self):
        return {
            'accounts': [s.status() for s in self.sessions],
        }

    def find(self, idx: int):
        if 0 <= idx < len(self.sessions):
            return self.sessions[idx]
        return None
