# 配置模块：data/config.yaml（不存在则从 config.example.yaml 拷贝生成）
import os
import shutil
import yaml

DEFAULTS = {
    'panel': {'host': '0.0.0.0', 'port': 8590, 'user': 'admin', 'password': 'admin123'},
    'points': {'claim_time': '08:05', 'catchup_on_start': True, 'poll_minutes': 10},
    'notify': {'enabled': False, 'wecom_webhook': '', 'cooldown_min': 30},
    'accounts': [],
}


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config(data_dir: str, cfg_path: str = None) -> dict:
    fp = cfg_path or os.path.join(data_dir, 'config.yaml')
    cur = {}
    if os.path.exists(fp):
        with open(fp, 'r', encoding='utf-8') as f:
            cur = yaml.safe_load(f) or {}
    cfg = _merge(DEFAULTS, cur)
    cfg['_file'] = fp
    cfg['_data_dir'] = data_dir
    return cfg
