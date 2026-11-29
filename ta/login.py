# 登录模块：TeleAgent（天翼星辰）账号密码登录 → operationToken
# 协议语义与本地已验证的 xingchenbaohuo-pdc lib/login.js 一致；
# HTTP 层关键坑：服务端风控按「HTTP 头名大小写」拦截 —— requests/curl_cffi 默认发
# User-Agent/Origin/Referer 这类首字母大写头 → 一律 10980004「接口错误」；
# Node undici / Chrome 都是全小写头 → 放行。因此本模块所有头名强制小写，
# JSON 用紧凑序列化（同 JSON.stringify）。
import base64
import json
import re
import time
import uuid

import requests

from Crypto.Cipher import AES, PKCS1_OAEP
from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Util.Padding import pad

from .captcha import solve_offset, CaptchaError

API = 'https://www.teleai.com.cn/teleai-api'
SUPER_CLIENT_ID = 'Z2veLLEHhZfq3hb5hWIwqJuPajIuasYi'
SUPER_REDIRECT = 'https://agent.teleai.com.cn/superCowork/sapi/cowork/auth?source=4&state=https://agent.teleai.com.cn/teleagent'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/137.0.0.0'
REFERER = 'https://www.teleai.com.cn/master-auth'
OK_CODE = '10980001'


class LoginError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def parse_jwt_exp(jwt: str):
    """解析 JWT 过期时间（unix 秒）；新版 operationToken 是不透明令牌（非 JWT）→ 返回 None"""
    try:
        payload = jwt.split('.')[1]
        payload += '=' * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload)).get('exp')
    except Exception:
        return None


def looks_like_jwt(s: str) -> bool:
    return bool(s) and s.count('.') == 2


class TeleLogin:
    def __init__(self, log, tag='Login', session=None):
        self.log = log
        self.tag = tag
        # 全小写默认头（风控白名单的关键）；requests 会按 dict 顺序原样发送
        self.session = session or requests.Session()
        self.session.headers.update({
            'user-agent': UA,
            'accept': 'application/json, text/plain, */*',
            'accept-encoding': 'gzip, deflate',
            'connection': 'keep-alive',
        })

    # ---------- HTTP ----------
    def _req(self, url, method='POST', body=None, headers=None, timeout=20):
        h = {
            'origin': 'https://www.teleai.com.cn',
            'referer': REFERER,
        }
        if body is not None:
            h['content-type'] = 'application/json'
        if headers:
            h.update({k.lower(): v for k, v in headers.items()})
        try:
            return self.session.request(
                method, url,
                # 紧凑 JSON，等价 JSON.stringify
                data=json.dumps(body, separators=(',', ':')).encode('utf-8') if body is not None else None,
                headers=h, timeout=timeout, allow_redirects=False,
            )
        except requests.exceptions.Timeout:
            raise LoginError(f'请求超时（{timeout}s）：{url}')
        except requests.exceptions.ConnectionError as e:
            raise LoginError(f'网络错误：{url}（{e.__class__.__name__}）')

    # ---------- AES-128-ECB + PKCS7（滑块 pointJson 加密） ----------
    def aes_ecb_b64(self, key: str, plain: str) -> str:
        c = AES.new(key.encode('utf-8'), AES.MODE_ECB)
        return _b64(c.encrypt(pad(plain.encode('utf-8'), 16)))

    # ---------- 滑块：最多 8 轮，间隔 2s 避免风控；全失败由 worker 自动退避重试 ----------
    def solve_captcha(self) -> str:
        for i in range(8):
            if i > 0:
                time.sleep(2)
            r = self._req(API + '/upms/public/captcha/get', body={'captchaType': 'blockPuzzle'}).json()
            d = (r or {}).get('repData') or {}
            if not d.get('originalImageBase64'):
                raise LoginError('验证码图获取失败')
            try:
                x = solve_offset(base64.b64decode(d['originalImageBase64']))
            except (CaptchaError, Exception) as e:
                self.log.warn(self.tag, f'滑块图识别失败（第 {i + 1} 次）：{e}，换一张')
                continue
            point_json = json.dumps({'x': x, 'y': 5}, separators=(',', ':'))
            check = self._req(API + '/upms/public/captcha/check', body={
                'captchaType': 'blockPuzzle',
                'pointJson': self.aes_ecb_b64(d['secretKey'], point_json),
                'token': d['token'],
            }).json()
            if check and check.get('repCode') == '0000':
                self.log.info(self.tag, f'滑块已自动通过（x={x}，第 {i + 1} 次）')
                # 服务端期望对象形式 {"captchaVerification": "..."}（JSON.stringify 后进 body）
                return {'captchaVerification': self.aes_ecb_b64(d['secretKey'], f"{d['token']}---{point_json}")}
            self.log.warn(self.tag, f'滑块校验未通过（x={x}），换一张重试（第 {i + 1} 次）')
        raise LoginError('滑块连续 8 轮未通过（图片出现过多干扰块），稍后将自动重试')

    # ---------- Set-Cookie 解析（跨域手动传递用） ----------
    def jar_from(self, resp) -> dict:
        try:
            cookies = resp.raw.headers.getlist('Set-Cookie')
        except Exception:
            merged = resp.headers.get('Set-Cookie', '')
            cookies = [c for c in merged.split(',') if '=' in c] if merged else []
        jar = {}
        for c in cookies:
            nv = c.strip().split(';')[0]
            i = nv.find('=')
            if i > 0:
                k, v = nv[:i].strip(), nv[i + 1:].strip()
                # 删除型 Cookie（值空、expires=1970）不覆盖已有的真值
                # （响应里常同时下发 domain=.teleai.com.cn 的真值和 domain=agent... 的删除指令）
                if v or k not in jar:
                    jar[k] = v
        return jar

    @staticmethod
    def cookie_header(jar: dict) -> dict:
        h = '; '.join(f'{k}={v}' for k, v in (jar or {}).items())
        return {'cookie': h} if h else {}

    # ---------- 账号密码登录 → operationToken ----------
    def _try_login_flow(self):
        """建立平台「登录流」会话（对应 ihpdc/xingchenbaohuo-pdc PR#2 的分析）：
        走一遍 agent cowork/auth → aicloud authorize → master-auth 重定向链，
        种下 uc_login_flow 等会话 Cookie，并从最终 URL 解析当前 redirect_uri/client_id。
        平台 2026-11 起 code 需在同登录流内兑换，海外/异地部署不建流会换不到
        operationToken。失败时返回默认值并清空 Cookie（回退直连流，国内实测可用）。
        """
        start = ('https://agent.teleai.com.cn/superCowork/sapi/cowork/auth'
                 '?source=4&state=https://agent.teleai.com.cn/teleagent')
        try:
            chain = self.session.get(start, timeout=10, allow_redirects=True)
            final_url = str(chain.url)
            from urllib.parse import unquote
            m = re.search(r'redirect_uri=([^&]+)', final_url)
            redirect_uri = unquote(m.group(1)) if m else SUPER_REDIRECT
            m = re.search(r'client_id=([^&]+)', final_url)
            client_id = m.group(1) if m else SUPER_CLIENT_ID
            n_cookies = len(self.session.cookies)
            if n_cookies == 0:
                raise LoginError('登录流未种下会话 Cookie')
            self.log.info(self.tag, f'登录流已建立（cookies={n_cookies}，client_id={client_id[:12]}…）')
            return redirect_uri, client_id
        except Exception as e:
            self.log.warn(self.tag, f'登录流建立失败（{str(e)[:60]}），回退直连流')
            try:
                self.session.cookies.clear()
            except Exception:
                pass
            return SUPER_REDIRECT, SUPER_CLIENT_ID

    def login_by_password(self, account: str, password: str) -> dict:
        if not account or not password:
            raise LoginError('账号或密码为空')
        account = str(account).strip().lower()  # AAD 绑定：服务端按小写账号解密

        redirect_uri, client_id = self._try_login_flow()

        key_res = self._req(API + '/upms/public/auth/getRsaPublicKey', method='GET').json()
        if not key_res or key_res.get('code') != OK_CODE:
            raise LoginError(f"获取公钥失败: {(key_res or {}).get('message')}")
        public_key = key_res['data']['publicKey']
        key_id = key_res['data']['keyId']

        captcha = self.solve_captcha()

        aes_key = uuid.uuid4().bytes          # 16 bytes
        iv = uuid.uuid4().bytes[:12]          # 12 bytes
        timestamp = int(time.time() * 1000)
        request_id = str(uuid.uuid4())
        aad = f'loginName={account}&keyId={key_id}&timestamp={timestamp}&requestId={request_id}&clientId={client_id}'

        gcm = AES.new(aes_key, AES.MODE_GCM, nonce=iv)
        gcm.update(aad.encode('utf-8'))
        ct, tag = gcm.encrypt_and_digest(password.encode('utf-8'))

        pub = RSA.import_key(base64.b64decode(public_key))
        # hash 与 MGF1 均为 SHA-256（等价 Node oaepHash:sha256）
        rsa = PKCS1_OAEP.new(pub, hashAlgo=SHA256)
        encrypted_key_iv = rsa.encrypt(aes_key + iv)

        body = {
            'loginName': account,
            'keyId': key_id,
            'timestamp': timestamp,
            'requestId': request_id,
            'redirectUri': redirect_uri,
            'clientId': client_id,
            'encryptedKeyIv': _b64(encrypted_key_iv),
            'ciphertext': _b64(ct),
            'tag': _b64(tag),
            'invitationCode': '',
            'captchaCheckResult': captcha,
            'publicKey': public_key,
        }
        login_resp = self._req(API + '/upms/public/auth/accountNameLogin', body=body)
        login = login_resp.json()
        if not login or login.get('code') != OK_CODE:
            msg = (login or {}).get('message') or '登录失败'
            code = (login or {}).get('code')
            raise LoginError(f'{msg}（code={code}）' if code else msg, code)
        data = login.get('data') or {}

        # 关键：登录响应 Set-Cookie 种官网 SSO 会话（operToken），回跳换票必须手动带上，
        # 否则 authorize 会 302 回 /master-auth 登录页，整条链拿不到 operationToken
        seed_jar = self.jar_from(login_resp)
        self.log.info(self.tag, f'密码校验通过，账号 {account}（登录响应 Cookie: {",".join(seed_jar) or "无"}）')

        redirect = data.get('redirectUri') or SUPER_REDIRECT
        if 'agent.teleai.com.cn' not in redirect:
            raise LoginError(f'服务端返回的回跳地址不是 agent 域（{redirect[:60]}），superCowork 通道可能已变更')
        self.log.info(self.tag, f'回跳地址：{redirect[:120]}')

        cb = self._req(redirect, method='GET', headers=self.cookie_header(seed_jar))
        jar = {**seed_jar, **self.jar_from(cb)}
        token = jar.get('operationToken')
        if not token:
            self.log.warn(self.tag, f'回跳响应：HTTP {cb.status_code}，'
                          f'Set-Cookie keys={list(self.jar_from(cb))}，Location={cb.headers.get("Location")!r}')
            loc = cb.headers.get('Location')
            if 300 <= cb.status_code < 400 and loc:
                from urllib.parse import urljoin
                token = self._follow_for_token(urljoin(redirect, loc), dict(jar))
            else:
                raise LoginError(f'回跳未拿到 operationToken（状态 {cb.status_code}，无跳转头）')
        if not looks_like_jwt(token):
            self.log.warn(self.tag, f'回跳拿到的 operationToken 不像 JWT（len={len(token)}），仍按原值使用')
        self.log.info(self.tag, f'已换取 operationToken（agent 域回跳，len={len(token)}）')
        return {'operationToken': token, 'expiresAt': data.get('expiresAt', 0),
                'refreshToken': data.get('refreshToken', '')}

    # ---------- 跳转链：手动带累积 Cookie，直到拿到 operationToken ----------
    def _follow_for_token(self, start_url: str, jar: dict) -> str:
        current = start_url
        jar = dict(jar or {})
        for hop in range(12):
            host = re.match(r'https?://([^/]+)', current).group(1) if re.match(r'https?://([^/]+)', current) else current
            try:
                res = self.session.get(current, headers={
                    'user-agent': UA,
                    'referer': REFERER,
                    'origin': 'https://www.teleai.com.cn',
                    **self.cookie_header(jar),
                }, allow_redirects=False, timeout=20)
            except Exception as e:
                raise LoginError(f'跳转链请求失败（{host}）: {e}')
            jar.update(self.jar_from(res))
            token = jar.get('operationToken')
            self.log.info(self.tag, f'跳转链第 {hop + 2} 跳：{host} → HTTP {res.status_code}，'
                          f'Location={(res.headers.get("Location") or "无")[:100]}，'
                          f'Set-Cookie={",".join(self.jar_from(res)) or "无"}')
            if token:
                return token
            loc = res.headers.get('Location')
            if 300 <= res.status_code < 400 and loc:
                from urllib.parse import urljoin
                current = urljoin(current, loc)
                continue
            m = None
            try:
                html = res.text
                m = re.search(r"window\.location(?:\.href)?\s*=\s*['\"]([^'\"]+)['\"]", html) \
                    or re.search(r"location\.replace\(\s*['\"]([^'\"]+)['\"]\s*\)", html)
            except Exception:
                pass
            if m:
                from urllib.parse import urljoin
                current = urljoin(current, m.group(1))
                continue
            break
        raise LoginError('跳转链未拿到 operationToken')
