"""
小浣熊签到核心逻辑 · 纯标准库 · 零第三方依赖

协议参考 L0NE-6/Raccoon-Daily 与 3166790565/raccoon-relay 的实测链路。
商汤小浣熊每日积分是「两步懒结算」:
  1) GET  /api/web/setting/v1/setting_info            激活当日 Web 会话
  2) POST /api/desktop/v1/login/points/grant          领取当日 daily_grant
余额与账单以服务端为准, 不以某一步 HTTP 200 判定成功。
"""

from __future__ import annotations

import json
import time
import base64
import urllib.parse
import urllib.request
import urllib.error
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta

from aes_cfb import encrypt_login_param

BASE = "https://xiaohuanxiong.com"
CST = timezone(timedelta(hours=8))  # 账单切日按北京时间

# 登录接口业务错误码 → 中文提示
AUTH_ERRORS = {
    200004: "手机号或密码错误",
    200005: "用户不存在",
    200006: "用户已存在",
    200009: "账号已被禁用",
    200011: "旧密码验证错误",
    200012: "登录凭证已过期, 请重试",
    200013: "手机号或密码错误",
    100002: "参数无效, 请检查手机号格式",
    100003: "参数加密异常(服务端解密失败)",
}


def _auth_msg(code, fallback="登录失败"):
    return AUTH_ERRORS.get(code, fallback)


# ---------------------------------------------------------------- 工具
def _today_cst() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d")


def _jwt_uid(token: str) -> str:
    """解 JWT 的 sub 作为 uid; 失败则退化为 token 尾哈希。"""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return str(data.get("sub") or data.get("uid") or "")
    except Exception:
        return ""


def _jwt_payload(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


def _token_remaining_min(token: str) -> int:
    """解 JWT exp, 返回剩余分钟(整数); 无法判断返回 None。"""
    data = _jwt_payload(token)
    exp = data.get("exp")
    if not isinstance(exp, (int, float)):
        return None
    return int((exp - time.time()) // 60)


def _rand_uid() -> str:
    import uuid
    return uuid.uuid4().hex[:8]


# ---------------------------------------------------------------- 数据
@dataclass
class Account:
    id: str
    name: str
    token: str = ""
    refresh_token: str = ""
    office_identity: str = ""
    # 账号密码登录凭据(小浣熊手机号+密码), 用于 token 失效时自动重登
    phone: str = ""
    nation_code: str = "86"
    password: str = ""
    # 运行态
    uid: str = ""
    balance: int = -1
    last_checkin_day: str = ""
    last_result: str = "未运行"
    last_at: str = ""
    token_exp: str = ""        # access 过期时间(ISO)
    onboarding: dict = field(default_factory=dict)  # 首登奖台账

    def public(self) -> dict:
        d = asdict(self)
        # 前端只回显脱敏 token / refresh / 密码
        d["token"] = _mask(self.token)
        d["refresh_token"] = _mask(self.refresh_token)
        d["password"] = _mask(self.password)
        # access token 剩余有效期(分钟), 前端据此展示「自动续期」状态
        d["token_remaining_min"] = _token_remaining_min(self.token)
        d["auto_relogin"] = bool(self.phone and self.password)
        return d


def _mask(s: str) -> str:
    if not s:
        return ""
    if len(s) <= 12:
        return s[:2] + "****"
    return s[:6] + "****" + s[-4:]


# ---------------------------------------------------------------- HTTP
def _req(method: str, path: str, acc: Account, *, body=None, extra=None,
         timeout=20):
    url = path if path.startswith("http") else BASE + path
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 Chrome/155.0.0.0 Safari/537.36"),
        "X-Client-Platform": "web",
        "X-Raccoon-Language": "zh",
    }
    if acc.token:
        headers["Authorization"] = f"Bearer {acc.token}"
    if acc.office_identity:
        headers["X-Org-Code"] = acc.office_identity
    if extra:
        headers.update(extra)

    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}
    except Exception as e:
        return 0, {"error": str(e)}


# ---------------------------------------------------------------- 登录
def login_with_password(phone: str, password: str, nation_code: str = "86"):
    """手机号+密码登录(官方 web 接口)。phone/password 走 AES-128-CFB 加密。
    成功返回 (access_token, refresh_token, office_identity); 失败抛 RuntimeError(中文提示)。"""
    acc = Account(id="_login", name="_login")
    body = {
        "nation_code": nation_code or "86",
        "phone": encrypt_login_param(phone),
        "password": encrypt_login_param(password),
    }
    status, js = _req("POST", "/api/web/auth/v1/login_with_password", acc,
                      body=body, extra={"Authorization": ""})
    if status != 200 or not js or js.get("code") not in (0, None):
        code = js.get("code") if isinstance(js, dict) else None
        try:
            code = int(code)
        except Exception:
            code = None
        raise RuntimeError(_auth_msg(code, (js or {}).get("message") if isinstance(js, dict) else "登录失败"))
    d = js.get("data") or js
    access = d.get("access_token") or d.get("accessToken") or ""
    refresh = d.get("refresh_token") or d.get("refreshToken") or ""
    if not access:
        raise RuntimeError("登录响应缺少 access_token")
    return access, refresh, (d.get("office_identity") or "")


def relogin(acc: Account) -> bool:
    """用已存的手机号+密码重新登录并刷新 token。返回是否成功。"""
    if not (acc.phone and acc.password):
        return False
    try:
        access, refresh, office = login_with_password(
            acc.phone, acc.password, acc.nation_code)
        acc.token = access
        if refresh:
            acc.refresh_token = refresh
        if office:
            acc.office_identity = office
        acc.uid = _jwt_uid(acc.token) or acc.uid
        acc.token_exp = (datetime.now(timezone.utc)
                         + timedelta(hours=2)).isoformat()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 续期
def refresh_token(acc: Account) -> bool:
    """用 refresh_token 换新的 access_token; 轮换结果写回 acc。"""
    if not acc.refresh_token:
        return False
    status, js = _req("POST", "/api/web/auth/v1/refresh_token", acc,
                      body={"refresh_token": acc.refresh_token},
                      extra={"Authorization": ""})
    if status == 200 and js:
        d = js.get("data") or js
        new_at = d.get("access_token") or d.get("accessToken") or ""
        new_rt = d.get("refresh_token") or d.get("refreshToken") or ""
        if new_at:
            acc.token = new_at
            if new_rt:
                acc.refresh_token = new_rt
            acc.uid = _jwt_uid(acc.token) or acc.uid
            return True
    return False


def _access_alive(acc: Account) -> bool:
    """优先用 JWT 真实 exp 判断; 提前 5 分钟视为需续期。"""
    rem = _token_remaining_min(acc.token)
    if rem is not None:
        return rem > 5
    if not acc.token_exp:
        return bool(acc.token)
    try:
        exp = datetime.fromisoformat(acc.token_exp)
        return datetime.now(timezone.utc) < exp - timedelta(minutes=5)
    except Exception:
        return bool(acc.token)


def ensure_token(acc: Account) -> bool:
    """保证 access 可用; 先续 refresh, 再退到手机号密码重登。返回是否可用。"""
    if _access_alive(acc):
        s, js = _req("GET", "/api/web/auth/v1/user_info", acc) if acc.token else (401, {})
        if s == 200:
            d = js.get("data") or js
            acc.uid = str(d.get("uid") or d.get("userId") or _jwt_uid(acc.token) or acc.uid)
            return True
    # refresh 续期
    if refresh_token(acc):
        s, js = _req("GET", "/api/web/auth/v1/user_info", acc)
        if s == 200:
            acc.token_exp = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
            d = js.get("data") or js
            acc.uid = str(d.get("uid") or d.get("userId") or _jwt_uid(acc.token) or acc.uid)
            return True
    # 手机号密码重登兜底
    if relogin(acc):
        s, _ = _req("GET", "/api/web/auth/v1/user_info", acc)
        if s == 200:
            return True
    return False


# ---------------------------------------------------------------- 余额/账单
def get_balance(acc: Account) -> int:
    """可用积分。官方字段是 available_points(个人) + enterprise_topup_points(企业充值)。"""
    status, js = _req("GET", "/api/web/points/v1/balance", acc)
    if status != 200:
        return -1
    d = js.get("data") or js
    if not isinstance(d, dict):
        return -1
    # 官方真实字段
    avail = d.get("available_points")
    topup = d.get("enterprise_topup_points")
    if isinstance(avail, (int, float)):
        total = int(avail) + (int(topup) if isinstance(topup, (int, float)) else 0)
        return total
    # 兼容旧/其它命名
    for k in ("balance", "credit", "points", "total"):
        if isinstance(d.get(k), (int, float)):
            return int(d[k])
    return -1


def daily_grants(acc: Account, today=None) -> list:
    """与 agent2api 一致：读取 type=all 账单，只认当天正数 daily_grant。"""
    today = today or _today_cst()
    grants = []
    cursor = ""
    seen = set()
    for _ in range(5):
        path = "/api/web/points/v2/bills?paging.limit=20&type=all"
        if cursor:
            path += "&cursor=" + urllib.parse.quote(cursor, safe="")
        status, js = _req("GET", path, acc, timeout=25)
        if status != 200:
            raise RuntimeError("账单查询返回 HTTP %s" % status)
        d = js.get("data") or js
        items = d.get("items")
        if not isinstance(items, list):
            raise RuntimeError("积分账单响应缺少 items")
        reached_previous_day = False
        for item in items:
            ts = item.get("grant_at") or item.get("created_at") or ""
            day = _ts_to_cst_day(ts)
            if day and day < today:
                reached_previous_day = True
            kind = item.get("biz_type")
            name = item.get("event_name") or ""
            try:
                points = int(float(item.get("points")))
            except (TypeError, ValueError):
                continue
            is_daily = kind == "daily_grant" or (kind is None and name == "每日积分发放")
            if is_daily and points > 0 and day == today:
                grants.append({"name": name, "points": points,
                               "at": str(item.get("created_at") or "")[11:19],
                               "expire_at": item.get("expire_at")})
        next_cursor = (d.get("next_cursor") or d.get("cursor")
                       or (d.get("paging") or {}).get("next_cursor")
                       or (d.get("paging") or {}).get("cursor") or "")
        has_more = d.get("has_more", (d.get("paging") or {}).get("has_more", bool(next_cursor)))
        if reached_previous_day or not items or not has_more or not next_cursor or next_cursor in seen:
            break
        seen.add(next_cursor)
        cursor = str(next_cursor)
    return grants


def _ts_to_cst_day(ts) -> str:
    if ts is None:
        return ""
    try:
        if isinstance(ts, (int, float)):
            if ts > 1e12:
                ts = ts / 1000
            return datetime.fromtimestamp(ts, CST).strftime("%Y-%m-%d")
        s = str(ts)
        # ISO 或 "2026-11-10 08:30:00"
        s = s.replace(" ", "T")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(CST).strftime("%Y-%m-%d")
    except Exception:
        str_ts = str(ts)[:10]
        return str_ts if len(str_ts) == 10 else ""


# ---------------------------------------------------------------- 首登奖
def claim_onboarding(acc: Account) -> list:
    """agent2api 首登任务：电脑端与手机端各结算一次，互不共享额度。"""
    results = []
    tasks = [
        ("desktop", "首次电脑端登录奖励", "/api/web/desktop/v1/login/points/grant", {
            "X-Client-Name": "raccoon-work",
            "X-Client-Platform": "desktop-linux",
            "X-Client-Version": "v1.1.5",
        }),
        ("mobile", "首次手机端登录奖励", "/api/web/mobile/v1/login/points/grant", {
            "X-Client-Platform": "app-android",
            "X-Client-Version": "v1.0.3",
        }),
    ]
    for key, title, path, headers in tasks:
        if acc.onboarding.get(key) == 1:
            results.append({"key": key, "title": title, "ok": True,
                            "already": True, "points": 0, "message": "已领取"})
            continue
        status, js = _req("POST", path, acc, body={}, extra=headers)
        d = js.get("data") or js
        granted = d.get("granted")
        if status == 200 and isinstance(granted, bool):
            points = 0
            if granted:
                try:
                    points = int((d.get("popup") or {}).get("points") or 3000)
                except (TypeError, ValueError):
                    points = 3000
            acc.onboarding[key] = 1
            results.append({"key": key, "title": title, "ok": True,
                            "already": not granted, "granted": granted, "points": points,
                            "message": ("领取成功 +%d" % points) if granted else "此前已领取"})
        else:
            results.append({"key": key, "title": title, "ok": False, "points": 0,
                            "message": (d.get("message") or js.get("message")
                                        or "领取失败：HTTP %s" % status)})
    acc.balance = get_balance(acc)
    return results


# ---------------------------------------------------------------- 主流程
def checkin(acc: Account, *, skip_onboarding=True) -> dict:
    """复刻 agent2api：桌面 setting_info 触发，账单 daily_grant 权威核对。"""
    res = {
        "id": acc.id, "name": acc.name, "ok": False, "today": _today_cst(),
        "action": "", "balance": acc.balance, "msg": "",
    }
    if not ensure_token(acc):
        res["msg"] = ("401 登录失效, 手机号密码自动重登也失败"
                      if (acc.phone and acc.password) else "401 登录失效, 需重新导入凭据")
        res["action"] = "relogin"
        _stamp(acc, res)
        return res

    today = _today_cst()
    try:
        previous = daily_grants(acc, today)
    except Exception:
        previous = None
    already = bool(previous)

    path = ("/api/web/org/user/office/v1/setting_info" if acc.office_identity
            else "/api/web/office/v3/setting_info")
    headers = {
        "X-Client-Name": "raccoon-work",
        "X-Client-Platform": "desktop-linux",
        "X-Client-Version": "v1.1.5",
        "X-Raccoon-Language": "zh",
    }
    status, js = _req("GET", path, acc, extra=headers)
    if status != 200:
        res["action"] = "relogin" if status == 401 else "trigger_failed"
        res["msg"] = "登录态已过期" if status == 401 else "每日积分触发失败：HTTP %s" % status
        _stamp(acc, res)
        return res
    data = js.get("data") or js
    res["settings"] = {"popups": data.get("point_grant_popups"),
                       "toast": data.get("point_grant_toast")}

    if already:
        grants = previous
        grants_error = None
    else:
        try:
            grants = daily_grants(acc, today)
            grants_error = None
        except Exception as e:
            grants, grants_error = [], str(e)
    points = sum(g["points"] for g in grants)
    res["points"] = points
    res["grants_today"] = grants
    bal = get_balance(acc)
    acc.balance = bal
    res["balance"] = bal

    if points > 0:
        res["ok"] = True
        res["action"] = "already" if already else "claimed"
        res["msg"] = "今日积分 +%d" % points
    elif grants_error:
        res["action"] = "unreadable"
        res["msg"] = "未能核对今日入账：%s" % grants_error
    else:
        res["action"] = "inactive"
        res["msg"] = "今日未见积分入账，尚未确认领取"
    _stamp(acc, res)
    return res


def _stamp(acc: Account, res: dict):
    acc.last_at = datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")
    if res["ok"]:
        acc.last_result = "成功 · " + res["msg"]
        if res["action"] in ("claimed", "verified", "already"):
            acc.last_checkin_day = res["today"]
    else:
        acc.last_result = "失败 · " + res["msg"]


# ---------------------------------------------------------------- 持久化
class Store:
    def __init__(self, path):
        self.path = path
        self.accounts: list[Account] = []
        self.settings: dict = {}
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self.settings = data.get("settings", {})
            self.accounts = [Account(**a) for a in data.get("accounts", [])]
        except FileNotFoundError:
            pass
        except Exception:
            pass

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({
                "settings": self.settings,
                "accounts": [asdict(a) for a in self.accounts],
            }, f, ensure_ascii=False, indent=2)
        time.sleep(0.01)
        import os
        os.replace(tmp, self.path)

    def get(self, acc_id):
        for a in self.accounts:
            if a.id == acc_id:
                return a
        return None

    def add(self, name, token, refresh_token="", office_identity="",
            phone="", nation_code="86", password=""):
        acc = Account(
            id=_rand_uid(), name=name or "账号",
            token=token, refresh_token=refresh_token,
            office_identity=office_identity,
            phone=phone, nation_code=nation_code or "86", password=password,
        )
        acc.uid = _jwt_uid(token)
        self.accounts.append(acc)
        self.save()
        return acc

    def remove(self, acc_id):
        self.accounts = [a for a in self.accounts if a.id != acc_id]
        self.save()
