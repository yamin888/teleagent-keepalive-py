# TeleAgent 多账号保活（Python 版）
# 用法：
#   python main.py run           # 保活 + 面板（默认）
#   python main.py login-test    # 只测一次登录（验证凭据/协议）
#   python main.py status        # 打印一次各账号状态
import argparse
import os
import sys
import threading

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get('TA_DATA_DIR') or os.path.join(ROOT, 'data')

from ta.config import load_config
from ta.log import Logger
from ta.notify import Notifier
from ta.runner import Runner


def make_runner(cfg_path=None):
    cfg = load_config(DATA_DIR, cfg_path)
    os.makedirs(DATA_DIR, exist_ok=True)
    log = Logger(DATA_DIR)
    notifier = Notifier(cfg.get('notify') or {}, log)
    runner = Runner(cfg, log, notifier)
    runner.build()
    return cfg, log, runner


def cmd_run(cfg_path=None):
    import uvicorn
    from ta.panel import build_app
    cfg, log, runner = make_runner(cfg_path)
    panel = cfg.get('panel') or {}
    n = len(runner.sessions)
    log.info('Main', f'共 {n} 个账号，错峰间隔 {runner.stagger_sec}s，面板 http://0.0.0.0:{panel.get("port", 8590)}')
    runner.start_all()
    app = build_app(runner, cfg, log)
    uvicorn.run(app, host=panel.get('host', '0.0.0.0'), port=int(panel.get('port', 8590)),
                log_config=None, access_log=False)


def cmd_login_test(cfg_path=None, index=0):
    cfg, log, runner = make_runner(cfg_path)
    s = runner.find(index)
    if not s:
        print('账号不存在')
        return 1
    print(f'测试登录：{s.mask_phone()}')
    try:
        s.do_login('login-test')
        exp = s.jwt_exp
        print(f'✅ 登录成功，JWT 过期时间：{exp and __import__("time").strftime("%Y-%m-%d %H:%M:%S", __import__("time").localtime(exp))}')
        ins = s.ka.resolve_instance()
        print(f'✅ 实例：{ins.get("id")}（status={ins.get("status")}）')
        url = s.ka.fresh_connect_url()
        print(f'✅ 换票成功：{url[:80]}…')
        r = s.api.refresh_points()
        print(f"✅ 积分余额：{r.get('balance')}")
        return 0
    except Exception as e:
        print(f'❌ 失败：{e}')
        return 1


def cmd_status(cfg_path=None):
    import json
    cfg, log, runner = make_runner(cfg_path)
    print(json.dumps(runner.status(), ensure_ascii=False, indent=2, default=str))


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace') if hasattr(sys.stdout, 'reconfigure') else None
    p = argparse.ArgumentParser(description='TeleAgent 多账号保活（Python 版）')
    p.add_argument('cmd', nargs='?', default='run', choices=['run', 'login-test', 'status'])
    p.add_argument('--config', default=None, help='配置文件路径（默认 data/config.yaml）')
    p.add_argument('--index', type=int, default=0, help='login-test 用：第几个账号')
    args = p.parse_args()
    if args.cmd == 'run':
        cmd_run(args.config)
    elif args.cmd == 'login-test':
        sys.exit(cmd_login_test(args.config, args.index))
    elif args.cmd == 'status':
        cmd_status(args.config)


if __name__ == '__main__':
    main()
