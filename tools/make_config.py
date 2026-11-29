"""一键安装的配置引导：从环境变量读取账号信息，生成 data/config.yaml（默认面板密码 admin）"""
import os
import sys

import yaml

sys.stdout.reconfigure(encoding='utf-8') if hasattr(sys.stdout, 'reconfigure') else None

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, 'data')
FP = os.path.join(DATA, 'config.yaml')

if os.path.exists(FP):
    print('CONFIG_EXISTS')
    sys.exit(0)

login = os.environ.get('TA_LOGIN', '').strip()
pwd = os.environ.get('TA_PASSWORD') or os.environ.get('TA_PWD', '')
if not login or not pwd:
    print('MISSING_INPUT')
    sys.exit(1)

# 面板默认账号密码 admin/admin（可在面板「全局配置」里改）
panel_pwd = 'admin'
cfg = {
    'panel': {'host': '0.0.0.0', 'port': 8591, 'user': 'admin', 'password': panel_pwd},
    'points': {'claim_time': '08:05', 'catchup_on_start': True, 'poll_minutes': 10},
    'notify': {'enabled': False, 'wecom_webhook': '', 'cooldown_min': 30},
    'stagger_sec': 20,
    'accounts': [{
        'phone': os.environ.get('TA_PHONE', '').strip(),
        'login_name': login,
        'password': pwd,
        'name': os.environ.get('TA_NAME', '').strip(),
        'enabled': True,
        'refresh_sec': 300,
        'claim_time': '08:05',
        'relogin_days': 7,
    }],
}
os.makedirs(DATA, exist_ok=True)
with open(FP, 'w', encoding='utf-8') as f:
    yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
print('PANEL_USER=admin')
print('PANEL_PWD=' + panel_pwd)
print('CONFIG_OK')
