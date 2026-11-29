# 🦝 小浣熊签到器 · Web 面板

商汤小浣熊（xiaohuanxiong.com）**多账号每日积分自动签到**，带暗色 Web 管理面板。

- **纯 Python 标准库**，无第三方依赖，`python app.py` 即可跑
- 多账号管理、Token **自动续期**（refresh 轮换落盘）
- 两步懒结算签到：`setting_info` 激活 → `points/grant` 领取 → **账单回读核对**，不以单步 200 判成功
- 自动补领一次性**首登奖**（桌面端/手机端各一次，本机台账防重复）
- 内置后台调度线程，按 `HH:MM` 定时自动签到，支持多时刻
- **行内勾选 + 批量操作**：全选后一次完成签到 / 刷新余额 / 领首登奖 / 导出 / 删除（删除需二次确认）
- Docker 一键部署，凭据只存本机 `./data`
- 单一 `ADMIN_TOKEN` 鉴权；仅监听回环时可选关闭

## 快速开始（Docker）

```bash
cp .env.example .env
# 编辑 .env: 至少填 RACCOON_ADMIN_TOKEN (生成: openssl rand -hex 16)
docker compose up -d --build
```

浏览器打开 `http://服务器IP:8788`，输入 ADMIN_TOKEN，右上角「➕ 添加账号」填入 Token 即可。

## 部署到 NAS（bind mount，改代码免重建镜像）

线上容器把宿主目录直接挂进 `/app`：

```
/vol1/1000/docker/raccoon-checkin-web  →  /app
/vol1/1000/docker/raccoon-checkin-web/data  →  凭据与运行数据
```

所以改 `app.py` / `core.py` / `static/index.html` 后只需上传 + 重启容器，不必重新构建镜像：

```bash
./deploy-nas.sh          # 上传源码并 restart 容器
./deploy-nas.sh --dry    # 只预览将执行的命令
```

> 重启会清空内存里的面板会话，需要重新登录一次。凭据在 `data/store.json`，不受影响。

容器由 fnos 面板直接管理（非 compose），`docker-compose.yml` 仅用于其它环境自建。

## 本地直接运行

```bash
python app.py                 # 默认 http://127.0.0.1:8788 本机自用免鉴权
# 对外:
RACCOON_HOST=0.0.0.0 RACCOON_ADMIN_TOKEN=你的随机串 python app.py
```

> 安全闸：`RACCOON_HOST` 非回环地址但未设 `RACCOON_ADMIN_TOKEN` 时，强制退回 `127.0.0.1`。管理面板不要直接裸露公网。

## 获取 Token

1. 浏览器登录小浣熊 → F12 → Network → 任一 API 请求复制 `Authorization: Bearer` 后的 JWT。
2. 或从桌面端 `~/.box-agent/config/auth.json`（旧版 `~/.office-raccoon/agent/config/auth.json`）拷贝 `access_token` / `refresh_token` / `office_identity`。

**务必带 refresh_token**，否则 access 约 2~3 小时过期后需手动重取。组织账号填第四段 office_identity，个人号留空。

## 环境变量（可选，启动期导入账号）

```
RACCOON_TOKENS=主号|eyJhbG...|eyJhbG...&小号|eyJhbG...|eyJhbG...|ORG_CODE
```

## 签到逻辑与结果码

| 情况 | 结果 |
|---|---|
| 账单核对到当日 `daily_grant` 入账 | ✅ 成功 |
| 今日已签（幂等） | ✅ 今日已签到 |
| 401 且续期失败 | ❌ 登录失效，需重新导入凭据 |
| 账单回读异常 / 凌晨延迟 | ⚠️ 不宣称成功，建议 01:30 后重跑 |

北京时间（UTC+8）切日；非中国时区部署也一致。

## 纯 GitHub Actions 场景

Web 服务适合常驻（Docker/NAS/服务器）。若只想用 Actions 定时签到，把 `core.py` + 一个几十行的 `main` 脚本（读 Secrets `RACCOON_TOKENS` → 循环 `core.checkin`）放进 `.github/workflows` 用 `schedule:` 触发即可，逻辑全在 `core.py` 里，无需起 Web。

## 目录

```
app.py      Web 后端 + 调度
core.py     签到/续期/账单/首登奖 核心
static/     前端(单文件 index.html)
Dockerfile  /  docker-compose.yml  /  .env.example
data/       运行数据(自动创建, 含凭据, 勿提交)
```

## 声明

仓库内容用于账号持有人维护自身权益。使用前确认账号与服务条款；接口可能随上游变更失效。
