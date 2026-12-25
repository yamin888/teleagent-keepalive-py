# Web 面板：FastAPI（状态总览 + 账号操作）
# 鉴权：面板账号密码登录（会话 Cookie）或 HTTP Basic（脚本调用）
import base64
import os
import secrets
import time

from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.responses import FileResponse, JSONResponse

from .clock import bj_now

STATIC_DIR = os.path.join(os.path.dirname(__file__), 'static')
COOKIE = 'panel_session'
SESSION_TTL = 7 * 86400


def build_app(runner, cfg, log):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    sessions_map = {}  # token -> expire_ts
    panel = cfg.get('panel') or {}

    # ---------- 鉴权 ----------
    def check_auth(request: Request):
        token = request.cookies.get(COOKIE)
        if token and sessions_map.get(token, 0) > time.time():
            return
        authz = request.headers.get('authorization') or ''
        if authz.startswith('Basic '):
            try:
                raw = base64.b64decode(authz[6:]).decode()
                user, pwd = raw.split(':', 1)
                if user == panel.get('user', 'admin') and pwd == panel.get('password', 'admin123'):
                    return
            except Exception:
                pass
        raise HTTPException(status_code=401, detail='未登录')

    @app.middleware('http')
    async def auth_middleware(request: Request, call_next):
        path = request.url.path
        if path in ('/login', '/login.html', '/api/panel/login') or path.startswith('/static/'):
            return await call_next(request)
        try:
            check_auth(request)
        except HTTPException:
            if path.startswith('/api/'):
                return JSONResponse({'ok': False, 'error': '未登录'}, status_code=401)
            return FileResponse(os.path.join(STATIC_DIR, 'login.html'), media_type='text/html',
                                headers={'cache-control': 'no-store'})
        return await call_next(request)

    # ---------- 面板登录 ----------
    @app.post('/api/panel/login')
    async def panel_login(request: Request):
        b = await request.json()
        if b.get('user') != panel.get('user', 'admin') or b.get('password') != panel.get('password', 'admin123'):
            log.warn('PanelAuth', f"面板登录失败：{b.get('user')}")
            return JSONResponse({'ok': False, 'error': '账号或密码不对'}, status_code=401)
        token = secrets.token_urlsafe(32)
        sessions_map[token] = time.time() + SESSION_TTL
        resp = JSONResponse({'ok': True})
        resp.set_cookie(COOKIE, token, max_age=SESSION_TTL, httponly=True, samesite='lax')
        log.info('PanelAuth', '面板登录成功（会话 Cookie 已签发）')
        return resp

    # ---------- 页面 ----------
    @app.get('/')
    async def index():
        return FileResponse(os.path.join(STATIC_DIR, 'index.html'), media_type='text/html',
                            headers={'cache-control': 'no-store'})

    @app.get('/login')
    async def login_page():
        return FileResponse(os.path.join(STATIC_DIR, 'login.html'), media_type='text/html',
                            headers={'cache-control': 'no-store'})

    @app.get('/favicon.ico')
    async def favicon():
        return Response(status_code=204)

    # ---------- JSON API ----------
    @app.get('/api/status')
    async def api_status(request: Request):
        st = runner.status()
        import json as _json
        return JSONResponse({'ok': True, 'time': time.strftime('%Y-%m-%d %H:%M:%S'), **st},
                            headers={'cache-control': 'no-store'})

    @app.post('/api/account/{idx}/relogin')
    async def api_relogin(idx: int, request: Request):
        s = runner.find(idx)
        if not s:
            return JSONResponse({'ok': False, 'error': '账号不存在'}, status_code=404)
        try:
            s.force_relogin = True
            await run_bg(s.ensure_fresh)
            if not s.jwt:
                return JSONResponse({'ok': False, 'error': s.last_error or '登录失败'}, status_code=500)
            return JSONResponse({'ok': True, 'expires_text': s.status()['expires_text']})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=500)

    @app.post('/api/account/{idx}/open')
    async def api_open(idx: int):
        s = runner.find(idx)
        if not s:
            return JSONResponse({'ok': False, 'error': '账号不存在'}, status_code=404)
        try:
            url = s.ka.fresh_connect_url()
            return JSONResponse({'ok': True, 'url': url})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=500)

    @app.post('/api/account/{idx}/restart')
    async def api_restart(idx: int):
        s = runner.find(idx)
        if not s:
            return JSONResponse({'ok': False, 'error': '账号不存在'}, status_code=404)
        try:
            await run_bg(s.ka.platform_restart)
            return JSONResponse({'ok': True})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=500)

    @app.post('/api/account/{idx}/cancel')
    async def api_cancel(idx: int):
        s = runner.find(idx)
        if not s:
            return JSONResponse({'ok': False, 'error': '账号不存在'}, status_code=404)
        try:
            await run_bg(s.ka.platform_cancel)
            return JSONResponse({'ok': True})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=500)

    @app.post('/api/account/{idx}/claim')
    async def api_claim(idx: int):
        s = runner.find(idx)
        if not s:
            return JSONResponse({'ok': False, 'error': '账号不存在'}, status_code=404)
        try:
            r = await run_bg(s.maybe_claim, force=True)
            if r and r.get('status') == 'busy':
                return JSONResponse({'ok': False, 'error': '领取任务正在执行，请稍后再试'}, status_code=409)
            return JSONResponse({'ok': True, 'result': r or s.last_result})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=500)

    @app.post('/api/account/{idx}/refresh_points')
    async def api_refresh_points(idx: int):
        s = runner.find(idx)
        if not s:
            return JSONResponse({'ok': False, 'error': '账号不存在'}, status_code=404)
        return JSONResponse(await run_bg(s.api.refresh_points))

    # ---------- 账号增删 ----------
    @app.post('/api/accounts/add')
    async def api_accounts_add(request: Request):
        b = await request.json()
        try:
            s = await run_bg(runner.add_account, b)
            return JSONResponse({'ok': True, 'name': s.name,
                                 'hint': '已启动登录，结果见卡片状态（约几秒到几十秒）'})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=400)

    @app.post('/api/accounts/{idx}/remove')
    async def api_accounts_remove(idx: int):
        try:
            name = await run_bg(runner.remove_account, idx)
            return JSONResponse({'ok': True, 'name': name})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=400)

    # ---------- 电源管理：定时重启计划 / 重置服务 ----------
    @app.post('/api/account/{idx}/plan')
    async def api_account_plan(idx: int, request: Request):
        b = await request.json()
        try:
            name = await run_bg(runner.update_account_plan, idx, b)
            return JSONResponse({'ok': True, 'name': name})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=400)

    @app.post('/api/account/{idx}/rebuild')
    async def api_account_rebuild(idx: int):
        s = runner.find(idx)
        if not s:
            return JSONResponse({'ok': False, 'error': '账号不存在'}, status_code=404)
        try:
            await run_bg(s.ka.platform_rebuild)
            return JSONResponse({'ok': True, 'hint': '重置已受理，系统盘软件与数据将被清除，约 2 分钟完成'})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=500)

    # ---------- 全局配置 ----------
    @app.get('/api/settings')
    async def api_settings_get():
        panel = cfg.get('panel') or {}
        return JSONResponse({
            'ok': True,
            'panel': {'user': panel.get('user', 'admin'), 'host': panel.get('host'),
                      'port': panel.get('port'), 'has_password': bool(panel.get('password'))},
            'points': cfg.get('points') or {},
            'notify': cfg.get('notify') or {},
            'stagger_sec': cfg.get('stagger_sec', 20),
            'autostart': await run_bg(runner.autostart_status),
        })

    @app.post('/api/settings')
    async def api_settings_post(request: Request):
        b = await request.json()
        try:
            await run_bg(runner.update_global, b)
            p = cfg.get('panel') or {}
            return JSONResponse({'ok': True,
                                 'hint': '已保存并热生效（host/port 修改需重启服务后生效）',
                                 'panel': {'user': p.get('user'), 'host': p.get('host'), 'port': p.get('port')}})
        except Exception as e:
            return JSONResponse({'ok': False, 'error': str(e)}, status_code=400)

    # ---------- 通知测试 ----------
    @app.post('/api/notify/test')
    async def api_notify_test(request: Request):
        """发一条测试通知：body 里的 wecom_webhook 优先（没保存也能先测），否则用已保存的配置"""
        try:
            b = await request.json()
        except Exception:
            b = {}
        if not isinstance(b, dict):
            b = {}
        ok, err = await run_bg(runner.notifier.send, '测试消息',
                               '收到这条消息，说明企微通知已配置成功。\n'
                               f'时间：{bj_now():%Y-%m-%d %H:%M:%S}',
                               b.get('wecom_webhook') or None)
        if ok:
            return JSONResponse({'ok': True})
        return JSONResponse({'ok': False, 'error': err or '发送失败'}, status_code=400)

    async def run_bg(fn, *a, **kw):
        # 阻塞网络调用丢线程池，避免卡住事件循环
        import anyio
        return await anyio.to_thread.run_sync(lambda: fn(*a, **kw))

    return app
