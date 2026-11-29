# 🦝 小浣熊签到器 · Web 面板

[![Python](https://img.shields.io/badge/Python-3.8%2B-3776AB?logo=python&logoColor=white)](#)
[![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)](#)
[![License](https://img.shields.io/github/license/zixiang0520/raccoon-checkin-web)](LICENSE)
[![Docker](https://img.shields.io/badge/docker-ghcr.io-2496ED?logo=docker&logoColor=white)](#)

商汤小浣熊（xiaohuanxiong.com）**多账号每日积分自动签到**，带暗色 Web 管理面板。

纯 Python 标准库实现，**零第三方依赖**，`python app.py` 或一个容器就能跑。凭据只存在自己的 `data/` 目录里。

> ⚠️ 本项目与商汤科技（SenseTime）无关，仅供账号持有人维护自身权益。接口可能随上游变更失效，请自行评估风险并遵守服务条款。

## 特性

- **纯标准库**，无第三方依赖，不需要 `pip install`
- **多账号管理**：手机号+密码登录、Token 导入、批量导入三种方式
- **Token 自动续期**：refresh token 轮换落盘；失效时用已存密码自动重登，无需手动干预
- **两步懒结算签到**：`setting_info` 激活 → `points/grant` 领取 → **账单回读核对**，不以单步 HTTP 200 判定成功
- **首登奖补领**：电脑端、手机端各一次，本机台账防重复
- **后台定时**：按 `HH:MM` 多时刻自动签到，**错过时间点会在 6 小时窗口内补跑**（重启、休眠都不会漏）
- **批量操作**：行内勾选 + 全选，一次完成签到 / 刷新余额 / 领首登 / 导出 / 删除
- **面板登录**：PBKDF2 密码摘要，凭据存本机，可随时在页面改用户名密码
- Docker 一键部署，amd64 / arm64 双架构镜像

## 快速开始

### 方式一：Docker（从源码构建，推荐）

不需要任何镜像仓库权限，clone 下来就能构建：

```bash
git clone https://github.com/zixiang0520/raccoon-checkin-web.git
cd raccoon-checkin-web

docker build -t raccoon-checkin-web .

docker run -d --name raccoon-checkin \
  --restart unless-stopped \
  -p 8788:8788 \
  -e TZ=Asia/Shanghai \
  -e RACCOON_ADMIN_USERNAME=admin \
  -e RACCOON_ADMIN_PASSWORD='换成你的强密码' \
  -v $(pwd)/data:/app/data \
  raccoon-checkin-web
```

浏览器打开 `http://服务器IP:8788`，用上面的用户名密码登录。

### 方式二：docker compose

```bash
git clone https://github.com/zixiang0520/raccoon-checkin-web.git
cd raccoon-checkin-web
cp .env.example .env
# 编辑 .env，至少填 RACCOON_ADMIN_PASSWORD（生成：openssl rand -hex 16）
docker compose up -d --build
```

### 方式三：已发布镜像（ghcr.io）

仓库打 tag 后会自动构建 amd64 / arm64 双架构镜像：

```bash
docker run -d --name raccoon-checkin \
  --restart unless-stopped -p 8788:8788 -e TZ=Asia/Shanghai \
  -e RACCOON_ADMIN_USERNAME=admin -e RACCOON_ADMIN_PASSWORD='换成你的强密码' \
  -v $(pwd)/data:/app/data \
  ghcr.io/zixiang0520/raccoon-checkin-web:latest
```

> 若 `docker pull` 报 not found，说明包可见性还是 private（GitHub 新建包的默认值），
> 请用方式一或方式二自行构建，仓库维护者可在 package 设置里改成 Public。

### 方式四：本地直接跑

```bash
git clone https://github.com/zixiang0520/raccoon-checkin-web.git
cd raccoon-checkin-web
python app.py                 # 默认 http://127.0.0.1:8788，仅本机可访问
```

要对外提供服务：

```bash
RACCOON_HOST=0.0.0.0 RACCOON_ADMIN_PASSWORD='你的强密码' python app.py
```

> `RACCOON_HOST` 为非回环地址但未设置面板密码时，服务会记录安全警告。**首次部署请先设好密码再暴露端口**，否则任何能访问页面的人都能接管面板。

## 添加账号

点右上角「➕ 添加账号」，三种方式任选：

**1. 账号密码登录（推荐）** — 填手机号 + 密码，面板会自动登录取 Token，之后过期也能自动重登。

**2. Token 导入** — 从浏览器或桌面端复制已有 Token：

- 浏览器登录小浣熊 → F12 → Network → 任一 API 请求里复制 `Authorization: Bearer` 后面的 JWT
- 或从桌面端 `~/.box-agent/config/auth.json`（旧版 `~/.office-raccoon/agent/config/auth.json`）拷贝 `access_token` / `refresh_token` / `office_identity`

Access token 约 2~3 小时过期，**务必一并填 refresh_token**，否则过期后需要手动重取。组织账号填 `office_identity`，个人号留空。

**3. 批量导入** — 每行一个，格式 `手机号----密码----备注`（备注可省），也支持逗号、Tab、`|` 分隔。已存在的手机号自动跳过，单条失败不影响其余。

## 签到结果怎么读

| 情况 | 面板显示 |
|---|---|
| 账单核对到当日 `daily_grant` 入账 | ✅ 今日已签 · 积分 +N |
| 今日已签（幂等再点一次） | ✅ 今日已签 · 积分 +N |
| 登录失效且续期/重登失败 | ❌ 今日未签 · 登录态失效，需重新导入凭据 |
| 账单回读异常或服务端延迟 | ⚠️ 今日未签 · 未查到积分入账，尚未确认领取 |

**不以单步 HTTP 200 判成功**——只有账单里真的查到当日入账才算。凌晨入账延迟属正常，建议 01:30 后重跑。

状态列永远是「今天」的口径：跨天后历史结果会自动加 `[MM-DD]` 前缀，不会再出现「昨天签的，今天显示今日已签」。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `RACCOON_HOST` | `0.0.0.0` | 监听地址 |
| `RACCOON_PORT` | `8788` | 监听端口 |
| `RACCOON_DATA_DIR` | `./data` | 数据目录（含凭据，勿公开） |
| `RACCOON_ADMIN_USERNAME` | `admin` | 首次初始化的面板用户名 |
| `RACCOON_ADMIN_PASSWORD` | 空 | 首次初始化的面板密码；之后以页面修改的为准 |
| `RACCOON_TOKENS` | 空 | 启动期一次性导入账号，见下 |

`RACCOON_TOKENS` 单条格式：`备注|access_token|refresh_token[|office_identity]`，多账号用换行或 `&` 分隔。

```bash
RACCOON_TOKENS='主号|eyJhbG...|eyJhbG...&小号|eyJhbG...|eyJhbG...|ORG_CODE'
```

## 定时签到

页面「⚙️ 自动签到设置」里开启并填时刻，例如 `08:30,20:00`，多个用逗号分隔，一律按**北京时间（UTC+8）**。

调度器不是「精确匹配某一分钟」，而是**到点后 6 小时内都算有效窗口**：

- 容器在这个时间段内重启 / 升级，会自动补跑当天漏掉的那次
- 触发记录写在 `data/store.json`，重启不会重复跑同一个计划
- 当天已经有账号签到成功，则只记录不重复执行
- 中午才把计划改成早就过去的时刻，不会突然补跑一整天

## 部署到 NAS（可选，热更新）

如果容器把项目目录 bind mount 到 `/app`，改代码不需要重建镜像：

```
/vol1/1000/docker/raccoon-checkin-web  →  /app
```

同步脚本 `deploy-nas.sh` 依赖飞牛 fnOS 的 [fnos-cli](https://github.com/zixiang0520/fnos-cli)：

```bash
FNOS_CLI=/path/to/fnos-cli \
REMOTE_DIR=/vol1/1000/docker/raccoon-checkin-web \
./deploy-nas.sh
```

> 重启容器会清空内存里的登录会话，需要重新登录面板一次。凭据在 `data/store.json`，不受影响。

## 纯 GitHub Actions 场景

不想常驻服务？可以把 `core.py` + `aes_cfb.py` + 一个几十行的入口脚本放进自己的仓库，用 `schedule:` 定时跑 `core.checkin`，账号 Token 放 Secrets：

```python
import os, json, core

store = core.Store("/tmp/store.json")
for seg in os.environ["RACCOON_TOKENS"].split("&"):
    name, at, rt, org = (seg.split("|") + ["", "", ""])[:4]
    store.add(name, at, rt, org)

for acc in store.accounts:
    print(acc.name, core.checkin(acc))
store.save()
```

签到逻辑全在 `core.py`，无需起 Web 服务。

## 数据与安全

- 所有凭据（Token、refresh token、账号密码、面板密码摘要）只写在本机 `data/store.json`，不上传任何第三方服务
- `.gitignore` / `.dockerignore` 均已排除 `data/`，不会被误提交
- 面板密码用 PBKDF2-HMAC-SHA256（310000 轮 + 随机盐）保存，会话 token 只存内存
- **`data/store.json` 含明文账号密码**（用于 Token 失效后自动重登），请自行做好磁盘权限与备份管理
- 面板默认不裸奔公网：需要公网访问时，建议放在反向代理 + HTTPS 后面

## 常见问题

**Q：签到显示「未查到积分入账，尚未确认领取」？**
积分入账有延迟，或当日额度已领完。建议 01:30 后再点一次；面板不会欺骗你显示成功。

**Q：Token 一直显示已过期？**
用「账号密码登录」方式添加的账号会自动重登；用 Token 导入的账号需要补填 refresh_token，或删掉重新用密码登录添加。

**Q：容器重启后要重新登录面板？**
面板会话只存内存（重启即失效），账号凭据不受影响。这是设计取舍，避免会话被持久化到磁盘。

**Q：部署在非中国时区会算错日期吗？**
不会。日志和切日统一按 UTC+8 计算，与容器时区无关。

**Q：会不会把我账号搞封？**
签到是串行执行的，避免并发触发上游风控；但自动签到本质是模拟客户端行为，风险请自行评估。

## 目录

```
app.py             Web 后端 + 定时调度 + 批量接口
core.py            签到 / 续期 / 账单核对 / 首登奖核心逻辑
aes_cfb.py         纯标准库 AES-128-CFB（上游登录参数加密用）
static/index.html  单文件前端（无构建步骤）
Dockerfile  docker-compose.yml  .env.example
deploy-nas.sh      可选的 fnOS 热更新脚本
data/              运行数据（自动创建，含凭据，勿提交）
```

## License

[MIT](LICENSE) © 2026 zixiang0520

本项目仅供学习与个人账号维护使用，请勿用于商业用途或批量养号。使用产生的任何后果由使用者自行承担。
