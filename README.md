# teleagent-keepalive-py

TeleAgent（天翼 AI 星辰）免费云电脑 **多账号保活 + 每日积分 + 电源管理** 面板，Python 实现。

> Python 移植版，协议与逻辑源自 [ihpdc/xingchenbaohuo-pdc](https://github.com/ihpdc/xingchenbaohuo-pdc)（Node.js，单账号），本版重写为 Python 并支持多账号并发、面板内增删账号与在线配置。

## 功能

- **多账号保活**：每账号独立线程，默认 5 分钟一轮（`instance/refresh` + `heartbeat` + `connect` 换票），多账号错峰启动
- **自动自愈**：实例关机/排队时自动 `instance/start` 拉起
- **每日积分**：定时领取福利社积分 + 启动补跑，每账号独立，面板显示领取结果与历史
- **登录态续期**：JWT 剩余天数不足自动重登；新版 operationToken（非 JWT）每日定期刷新 + 401 即时重登；重启服务自动恢复登录态
- **电源管理**：每账号定时重启计划（每日/每周）· 立即重启 · 重置服务（rebuild）· 取消排队
- **Web 面板**：账号增删（面板内直接加号登录）· 全局配置在线改（热生效）· 企微通知
- **滑块验证码全自动**：本地识别缺口，无需打码平台

## 快速开始

### 方式一：Windows 一键安装（推荐，傻瓜式）

1. 下载本项目（Code → Download ZIP，解压）
2. **双击 `install.bat`** —— 自动完成：安装 Python（国内镜像，无需管理员）→ 装依赖 → 问答式生成配置（自动生成面板密码）
3. 安装完自动启动并打开浏览器 `http://127.0.0.1:8591`

以后每次开机，双击 `start.bat` 即可（关闭窗口 = 停止保活）。
**开机自启默认已启用**（安装时自动注册计划任务，云电脑重启后保活自动拉起），可在面板「⚙ 全局配置」里随时开关。

### 方式二：Docker（服务器/NAS）

```bash
docker compose up -d --build
```

浏览器打开 `http://<服务器IP>:8591`。账号在 `data/config.yaml` 里配置（首次启动自动生成模板）。

### 方式三：手动（任何平台）

```yaml
panel:
  host: 0.0.0.0
  port: 8591
  user: admin
  password: "admin"               # 默认 admin/admin，公网暴露务必修改

accounts:
  - phone: "13800000000"        # 手机号（展示用，选填）
    login_name: "your_username" # 登录名（实测部分账号需用用户名而非手机号）
    password: "你的登录密码"
    name: "别名"                # 面板显示名（选填）
    refresh_sec: 300            # 保活间隔
    claim_time: "08:05"         # 每日积分领取时间
```

### 3. 运行

```bash
python -X utf8 main.py run           # 保活 + 面板
python -X utf8 main.py login-test    # 只测一次登录（验证凭据）
python -X utf8 main.py status        # 打印各账号状态 JSON
```

浏览器打开 `http://127.0.0.1:8591`（账号密码即 panel 配置）。

> Windows 一键安装的用户无需手动操作以上步骤。

## 面板功能一览

| 区域 | 说明 |
|---|---|
| 账号卡片 | 实例状态 / 登录态 / 保活轮次 / 积分余额 / 最近领取记录 |
| ➕ 添加账号 | 填登录名+密码即自动登录并加入保活（写回配置） |
| 🗑 移除账号 | 停止该账号保活并从配置删除 |
| ⏱ 定时重启 | 每日/每周定时重启云电脑，与积分领取自动错开 |
| ⚠ 重置服务 | 平台 rebuild，需输入 RESET 二次确认（清系统盘） |
| ⚙ 全局配置 | 面板密码 / 企微通知 / 错峰间隔 / 领取参数，热生效 |

## 登录协议（逆向要点，供后来者少踩坑）

1. **`captchaCheckResult` 必须是对象** `{"captchaVerification": "<AES-128-ECB b64>"}`，不是裸字符串，否则接口一律返回 10980004
2. **登录响应的 Set-Cookie（operToken 官网 SSO 会话）必须手动带到回跳请求**——跨域 Cookie 不会自动发
3. **回跳响应同时含真值与删除型 Cookie**（不同 domain 的 `operationToken=`），简化解析会被空值覆盖真值
4. 滑块图可能含干扰拼图块，按最大白色描边连通域识别；全失败时退避自动重试即可
5. 新版 `operationToken` 是**不透明令牌**（非 JWT，无 exp 字段），过期管理需容错
6. 部分账号**登录名要用用户名而非手机号**
7. 平台 2026-11 起采用「登录流」授权：`code` 必须在同一 `uc_login_flow` 会话内兑换，否则换不到 operationToken（见 [ihpdc/xingchenbaohuo-pdc PR#2](https://github.com/ihpdc/xingchenbaohuo-pdc/pull/2) 的分析）。本版登录前先走 authorize 链路建流并带回退，海外/异地部署同样适用

## 常见问题

**Q: 提示"滑块连续 N 轮未通过"？**
偶发即可，worker 会自动退避重试；频繁出现说明该 IP 触发风控，降低登录频率、错峰启动。

**Q: 取消排队是什么？**
免费云电脑资源紧张时开机会进入等待队列（状态 5）。"取消排队"= 调用平台 `instance/cancel` 退出队列，用于队列卡死时重新排队自救。不删数据、不影响实例。

**Q: 能看到每台云电脑的配置/IP 吗？**
平台管理接口不回传云主机内部规格与 IP，本工具不做无意义的猜测展示。

## 免责声明

- 本项目仅供个人学习与研究，用于保持**自己账号**的免费云电脑活跃
- 使用第三方工具操作账号存在违反平台服务条款、被风控/封号的风险，请自行评估
- 请勿用于商业用途或攻击平台资源调度
- 仓库及 `data/` 目录含凭据的文件切勿泄露

## 致谢

- [ihpdc/xingchenbaohuo-pdc](https://github.com/ihpdc/xingchenbaohuo-pdc) — 协议逆向与原始实现

## License

MIT
