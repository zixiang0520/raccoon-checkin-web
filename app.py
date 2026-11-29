"""商汤小浣熊多账号签到 · Web 面板 · 零第三方依赖（http.server）。

启动：
    python3 app.py
环境变量：
    RACCOON_HOST          监听地址，默认 0.0.0.0
    RACCOON_PORT          端口，默认 8788
    RACCOON_DATA_DIR      数据目录，默认 ./data
    RACCOON_ADMIN_USERNAME 首次初始化面板用户名，默认 admin
    RACCOON_ADMIN_PASSWORD 首次初始化面板密码；面板修改后以 NAS 数据目录为准
    RACCOON_ADMIN_TOKEN   旧版管理口令，仅用于第一次初始化登录密码
    RACCOON_TOKENS        启动期一次性导入账号；多账号换行或 & 分隔，
                          单条格式：备注|access_token|refresh_token[|office_identity]
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import core

HOST = os.environ.get("RACCOON_HOST", "0.0.0.0")
PORT = int(os.environ.get("RACCOON_PORT", "8788"))
DATA_DIR = os.environ.get("RACCOON_DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
ADMIN_USERNAME = os.environ.get("RACCOON_ADMIN_USERNAME", "admin")
# 仅用于首次初始化；面板修改后凭据持久化在 data/store.json。
INITIAL_PASSWORD = os.environ.get("RACCOON_ADMIN_PASSWORD") or os.environ.get("RACCOON_ADMIN_TOKEN", "")
SESSION_TTL = 7 * 24 * 3600
SESSIONS = {}         # 随机会话 ID -> 过期 Unix 时间；不保存登录密码
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CST = timezone(timedelta(hours=8))

os.makedirs(DATA_DIR, exist_ok=True)
STORE = core.Store(os.path.join(DATA_DIR, "store.json"))
LOCK = threading.Lock()
LOGS = []          # [{ts, level, msg}]
SCHED_STOP = threading.Event()
SCHED_THREAD = None


# ---------------------------------------------------------------- 面板凭据
# 用户名和 PBKDF2 密码摘要存 data/store.json；环境变量只负责第一次初始化。
def _new_password_record(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)
    return (base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"))


def _password_matches(password, salt_text, expected_text):
    if not salt_text or not expected_text:
        return False
    try:
        salt = base64.b64decode(salt_text)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)
        return hmac.compare_digest(base64.b64encode(actual).decode("ascii"), expected_text)
    except Exception:
        return False


def _panel_auth_enabled():
    return bool(STORE.settings.get("panel_password_hash"))


def ensure_panel_credentials():
    changed = False
    if not STORE.settings.get("panel_username"):
        STORE.settings["panel_username"] = ADMIN_USERNAME
        changed = True
    if INITIAL_PASSWORD and not _panel_auth_enabled():
        salt, digest = _new_password_record(INITIAL_PASSWORD)
        STORE.settings["panel_password_salt"] = salt
        STORE.settings["panel_password_hash"] = digest
        changed = True
    if changed:
        STORE.save()


def log(msg, level="info"):
    entry = {"ts": datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S"), "level": level, "msg": msg}
    with LOCK:
        LOGS.append(entry)
        del LOGS[:-500]
    print("[%s] %s" % (entry["ts"], msg), flush=True)


def state_payload():
    with LOCK:
        accs = [a.public() for a in STORE.accounts]
        # 登录摘要和 salt 只留在服务端，绝不下发到浏览器。
        # last_fired_key 是调度器内部记录，前端不需要。
        settings = {k: v for k, v in STORE.settings.items()
                    if not k.startswith("panel_") and not k.startswith("last_fired")}
        panel = {"username": STORE.settings.get("panel_username", ADMIN_USERNAME)}
    settings.setdefault("auto_enabled", False)
    settings.setdefault("checkin_times", "08:30")
    return {"accounts": accs, "settings": settings, "panel": panel}


def do_checkin(acc_id):
    acc = STORE.get(acc_id)
    if not acc:
        return None
    res = core.checkin(acc)
    with LOCK:
        STORE.save()
    log("%s：%s" % (acc.name, res.get("msg", "")), "ok" if res.get("ok") else "err")
    return res


def checkin_all(ids=None):
    wanted = set(ids) if ids else None
    with LOCK:
        targets = [a.id for a in STORE.accounts if wanted is None or a.id in wanted]
    log("触发签到，共 %d 个账号" % len(targets))
    for i in targets:
        try:
            do_checkin(i)
        except Exception as e:
            log("签到异常：%s" % e, "err")


def refresh_balance(ids=None):
    wanted = set(ids) if ids else None
    with LOCK:
        accs = [a for a in STORE.accounts if wanted is None or a.id in wanted]
    for a in accs:
        try:
            core.ensure_token(a)
            a.balance = core.get_balance(a)
        except Exception as e:
            log("%s 余额刷新失败：%s" % (a.name, e), "err")
    with LOCK:
        STORE.save()
    log("余额刷新完成（%d 个账号）" % len(accs))


# ---------------------------------------------------------------- 批量操作
MAX_BULK = 200


def _bulk_targets(ids):
    wanted = set(ids)
    with LOCK:
        return [a for a in STORE.accounts if a.id in wanted]


def bulk_onboarding(ids):
    """批量领取首登奖：每号 desktop / mobile 各结算一次，返回逐号明细。"""
    accs = _bulk_targets(ids)
    if not accs:
        return {"ok": False, "total": 0, "succeeded": 0, "points": 0,
                "results": [], "error": "选中账号不存在"}

    def one(acc):
        try:
            if not core.ensure_token(acc):
                return {"id": acc.id, "name": acc.name, "ok": False, "points": 0,
                        "message": "登录态已过期，自动续期失败"}
            rs = core.claim_onboarding(acc)
            return {"id": acc.id, "name": acc.name,
                    "ok": all(r["ok"] for r in rs),
                    "points": sum(r["points"] for r in rs),
                    "message": "；".join(r["title"] + "：" + r["message"] for r in rs)}
        except Exception as e:
            return {"id": acc.id, "name": acc.name, "ok": False, "points": 0,
                    "message": str(e)}

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(one, accs))
    with LOCK:
        STORE.save()
    succeeded = sum(1 for r in results if r["ok"])
    points = sum(r["points"] for r in results)
    log("批量首登：%d/%d 成功，本次共 +%d 积分" % (succeeded, len(results), points),
        "ok" if succeeded == len(results) else "err")
    return {"ok": succeeded == len(results), "total": len(results),
            "succeeded": succeeded, "points": points, "results": results}


def bulk_export(ids):
    wanted = set(ids)
    with LOCK:
        return [{"name": a.name, "access_token": a.token,
                 "refresh_token": a.refresh_token,
                 "office_identity": a.office_identity}
                for a in STORE.accounts if a.id in wanted]


def bulk_delete(ids):
    wanted = set(ids)
    with LOCK:
        before = len(STORE.accounts)
        STORE.accounts = [a for a in STORE.accounts if a.id not in wanted]
        removed = before - len(STORE.accounts)
        STORE.save()
    if removed:
        log("批量删除 %d 个账号" % removed)
    return removed


# ---------------------------------------------------------------- 定时调度
CATCHUP_WINDOW_MIN = 360   # 错过计划时刻后，仍可补跑的时间窗（分钟）


def _parse_times(raw):
    """把 "08:30, 20:00" 解析成 [(540, "08:30"), (1200, "20:00")]，非法项忽略。"""
    out = []
    for part in str(raw or "").split(","):
        part = part.strip()
        m = re.match(r"^(\d{1,2}):(\d{2})$", part)
        if not m:
            continue
        h, mi = int(m.group(1)), int(m.group(2))
        if h <= 23 and mi <= 59:
            out.append((h * 60 + mi, "%02d:%02d" % (h, mi)))
    return sorted(set(out))


def _signed_today():
    today = datetime.now(CST).strftime("%Y-%m-%d")
    with LOCK:
        return any(a.last_checkin_day == today for a in STORE.accounts)


def _due_plan(settings, now=None):
    """返回此刻应当触发的计划标签，不需要触发时返回 None。

    用「到达计划点 + 补跑时间窗」而不是精确匹配当前分钟：容器重启、
    调度线程卡顿、系统休眠都不会让当天的自动签到永久丢失。
    """
    now = now or datetime.now(CST)
    if not settings.get("auto_enabled"):
        return None
    today = now.strftime("%Y-%m-%d")
    now_min = now.hour * 60 + now.minute
    fired = str(settings.get("last_fired_key") or "")
    for target_min, label in _parse_times(settings.get("checkin_times")):
        if fired == today + " " + label:
            continue
        if target_min <= now_min <= target_min + CATCHUP_WINDOW_MIN:
            return label
    return None


def _scheduler():
    while not SCHED_STOP.is_set():
        try:
            s = STORE.settings
            label = _due_plan(s)
            if label:
                today = datetime.now(CST).strftime("%Y-%m-%d")
                # 先落盘触发标记，避免多轮循环或重启后重复跑同一计划
                with LOCK:
                    s["last_fired_key"] = today + " " + label
                    STORE.save()
                if _signed_today():
                    log("计划时间 %s 已到，今日已有签到记录，跳过" % label)
                else:
                    log("到达计划时间 %s，自动签到" % label)
                    checkin_all()
        except Exception as e:
            log("调度异常：%s" % e, "err")
        SCHED_STOP.wait(20)


def start_scheduler():
    global SCHED_THREAD
    if SCHED_THREAD and SCHED_THREAD.is_alive():
        return
    SCHED_STOP.clear()
    SCHED_THREAD = threading.Thread(target=_scheduler, daemon=True)
    SCHED_THREAD.start()


# ---------------------------------------------------------------- 批量导入
def parse_account_batch(text):
    """每行一个账号：手机号----密码[----备注]，也支持逗号、Tab 或 |。"""
    items = []
    for line_no, raw in enumerate((text or "").replace("\r", "").split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "----" in line:
            seg = line.split("----", 2)
        elif "\t" in line:
            seg = line.split("\t", 2)
        elif "|" in line:
            seg = line.split("|", 2)
        elif "," in line or "，" in line:
            seg = re.split("[,，]", line, maxsplit=2)
        else:
            raise ValueError("第 %d 行格式错误，请使用：手机号----密码----备注（备注可省略）" % line_no)
        phone = seg[0].strip()
        password = seg[1].strip() if len(seg) > 1 else ""
        name = seg[2].strip() if len(seg) > 2 else ""
        if not phone or not password:
            raise ValueError("第 %d 行缺少手机号或密码" % line_no)
        items.append({"phone": phone, "password": password, "name": name, "line": line_no})
    if not items:
        raise ValueError("请至少输入一个账号")
    if len(items) > 200:
        raise ValueError("单次最多导入 200 个账号")
    return items


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # ---- 工具 ----
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            self._send(404, {"error": "not found"})
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            return json.loads(raw or b"{}")
        except Exception:
            return {}

    def _authed(self):
        if not _panel_auth_enabled():
            return True
        token = self.headers.get("X-Auth", "")
        if not token:
            return False
        with LOCK:
            expires = SESSIONS.get(token, 0)
            if expires <= time.time():
                SESSIONS.pop(token, None)
                return False
            return True

    def _login(self):
        body = self._body()
        username = str(body.get("username") or "")
        password = str(body.get("password") or "")
        with LOCK:
            saved_username = str(STORE.settings.get("panel_username", ADMIN_USERNAME))
            salt = STORE.settings.get("panel_password_salt", "")
            expected = STORE.settings.get("panel_password_hash", "")
        if not expected:
            self._send(200, {"ok": True, "token": "", "expires_in": 0})
            return
        user_ok = hmac.compare_digest(username, saved_username)
        password_ok = _password_matches(password, salt, expected)
        if not (user_ok and password_ok):
            self._send(401, {"error": "用户名或密码错误"})
            return
        token = secrets.token_urlsafe(32)
        expires = time.time() + SESSION_TTL
        with LOCK:
            now = time.time()
            for old_token, old_expires in list(SESSIONS.items()):
                if old_expires <= now:
                    SESSIONS.pop(old_token, None)
            SESSIONS[token] = expires
        log("面板登录成功：%s" % saved_username)
        self._send(200, {"ok": True, "token": token, "expires_in": SESSION_TTL})

    def _logout(self):
        token = self.headers.get("X-Auth", "")
        with LOCK:
            SESSIONS.pop(token, None)
        self._send(200, {"ok": True})

    def _change_panel_credentials(self, body):
        current_password = str(body.get("current_password") or "")
        new_username = str(body.get("new_username") or "").strip()
        new_password = str(body.get("new_password") or "")
        confirm_password = str(body.get("confirm_password") or "")
        if not new_username or len(new_username) > 64:
            self._send(400, {"error": "用户名长度为 1～64 个字符"})
            return
        if len(new_password) < 8 or len(new_password) > 256:
            self._send(400, {"error": "新密码长度至少 8 位"})
            return
        if new_password != confirm_password:
            self._send(400, {"error": "两次输入的新密码不一致"})
            return
        with LOCK:
            salt = STORE.settings.get("panel_password_salt", "")
            expected = STORE.settings.get("panel_password_hash", "")
        if expected and not _password_matches(current_password, salt, expected):
            self._send(400, {"error": "当前密码错误"})
            return
        new_salt, new_digest = _new_password_record(new_password)
        with LOCK:
            STORE.settings["panel_username"] = new_username
            STORE.settings["panel_password_salt"] = new_salt
            STORE.settings["panel_password_hash"] = new_digest
            STORE.save()
            SESSIONS.clear()  # 修改凭据后，所有旧会话都需要重新登录
        log("面板登录账号已修改：%s" % new_username)
        self._send(200, {"ok": True, "reauth": True})

    # ---- 路由 ----
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send(200, {"ok": True, "ts": time.time()})
            return
        if path in ("/", "/index.html"):
            self._file(os.path.join(BASE_DIR, "static", "index.html"), "text/html; charset=utf-8")
            return
        if not self._authed():
            self._send(401, {"error": "unauthorized"})
            return
        if path == "/api/state":
            self._send(200, state_payload())
        elif path == "/api/accounts/export":
            export_id = ""
            if "?" in self.path:
                for param in self.path.split("?", 1)[1].split("&"):
                    if param.startswith("id="):
                        export_id = param[3:]
                        break
            with LOCK:
                accounts = [{"name": a.name, "access_token": a.token,
                             "refresh_token": a.refresh_token,
                             "office_identity": a.office_identity}
                            for a in STORE.accounts if not export_id or a.id == export_id]
            if export_id and not accounts:
                self._send(404, {"error": "账号不存在"})
                return
            self._send(200, {"accounts": accounts, "total": len(accounts)})
        elif path == "/api/logs":
            with LOCK:
                logs = list(LOGS)[-200:]
            self._send(200, {"logs": logs})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/login":
            self._login()
            return
        if path == "/api/logout":
            self._logout()
            return
        if not self._authed():
            self._send(401, {"error": "unauthorized"})
            return
        body = self._body()
        if path == "/api/panel_credentials":
            self._change_panel_credentials(body)
        elif path == "/api/accounts":
            token = (body.get("token") or "").strip()
            if not token:
                self._send(400, {"error": "Access Token 不能为空"})
                return
            refresh = (body.get("refresh_token") or "").strip()
            uid = core._jwt_uid(token)
            with LOCK:
                duplicate = any(a.token == token or (refresh and a.refresh_token == refresh)
                                or (uid and a.uid == uid) for a in STORE.accounts)
            if duplicate:
                self._send(409, {"error": "该账号已添加，请勿重复导入"})
                return
            with LOCK:
                acc = STORE.add(body.get("name") or "账号", token,
                                body.get("refresh_token") or "",
                                body.get("office_identity") or "",
                                body.get("phone") or "",
                                body.get("nation_code") or "86",
                                body.get("password") or "")
            log("添加账号：%s" % acc.name)
            self._send(200, {"ok": True, "account": acc.public()})
        elif path == "/api/accounts/login":
            # 账号密码登录：手机号+密码 → 官方接口换 token → 入库
            name = (body.get("name") or "").strip()
            phone = (body.get("phone") or "").strip()
            password = str(body.get("password") or "")
            nation_code = (body.get("nation_code") or "86").strip()
            if not phone or not password:
                self._send(400, {"error": "手机号和密码不能为空"})
                return
            with LOCK:
                duplicate = any(a.phone == phone and (a.nation_code or "86") == nation_code
                                for a in STORE.accounts)
            if duplicate:
                self._send(409, {"error": "手机号 %s 已添加，请勿重复添加" % phone})
                return
            try:
                access, refresh, office = core.login_with_password(
                    phone, password, nation_code)
            except Exception as e:
                self._send(400, {"error": str(e)})
                return
            with LOCK:
                acc = STORE.add(name or phone, access, refresh,
                                office, phone, nation_code, password)
            # 登录成功后立刻拉一次余额, 加完号积分当场就有
            try:
                bal = core.get_balance(acc)
                with LOCK:
                    acc.balance = bal
                    STORE.save()
            except Exception as e:
                log("%s 拉取余额失败：%s" % (acc.name, e), "err")
            log("账号密码登录成功并添加：%s（%s）" % (acc.name, phone))
            self._send(200, {"ok": True, "account": acc.public()})
        elif path == "/api/accounts/batch":
            nation_code = str(body.get("nation_code") or "86").strip()
            try:
                items = parse_account_batch(str(body.get("text") or ""))
            except ValueError as e:
                self._send(400, {"error": str(e)})
                return
            results = []
            imported = skipped = failed = 0
            for item in items:
                phone, password = item["phone"], item["password"]
                name = item["name"] or phone
                with LOCK:
                    exists = any(a.phone == phone and a.nation_code == nation_code
                                 for a in STORE.accounts)
                if exists:
                    skipped += 1
                    results.append({"phone": phone, "name": name, "ok": False,
                                    "skipped": True, "message": "账号已存在，已跳过"})
                    continue
                try:
                    access, refresh, office = core.login_with_password(
                        phone, password, nation_code)
                    with LOCK:
                        acc = STORE.add(name, access, refresh, office,
                                        phone, nation_code, password)
                    try:
                        bal = core.get_balance(acc)
                        with LOCK:
                            acc.balance = bal
                            STORE.save()
                    except Exception as e:
                        log("批量导入：%s 拉取余额失败：%s" % (name, e), "err")
                    imported += 1
                    results.append({"phone": phone, "name": name, "ok": True,
                                    "skipped": False, "message": "导入成功"})
                    log("批量导入成功：%s（%s）" % (name, phone))
                except Exception as e:
                    failed += 1
                    results.append({"phone": phone, "name": name, "ok": False,
                                    "skipped": False, "message": str(e)})
                    log("批量导入失败：%s（%s）：%s" % (name, phone, e), "err")
            self._send(200, {"ok": True, "total": len(items), "imported": imported,
                             "skipped": skipped, "failed": failed, "results": results})
        elif path == "/api/accounts/onboarding":
            acc = STORE.get(body.get("id"))
            if not acc:
                self._send(404, {"error": "账号不存在"})
                return
            if not core.ensure_token(acc):
                self._send(401, {"error": "登录态已过期，自动续期失败"})
                return
            results = core.claim_onboarding(acc)
            with LOCK:
                STORE.save()
            points = sum(r["points"] for r in results)
            ok = all(r["ok"] for r in results)
            log("%s 首登奖励：本次 +%d，电脑端/手机端状态已更新" % (acc.name, points),
                "ok" if ok else "err")
            self._send(200, {"ok": ok, "results": results, "points": points,
                             "balance": acc.balance})
        elif path == "/api/accounts/delete":
            with LOCK:
                STORE.remove(body.get("id"))
            log("删除账号 %s" % body.get("id"))
            self._send(200, {"ok": True})
        elif path == "/api/checkin":
            res = do_checkin(body.get("id"))
            if res is None:
                self._send(404, {"error": "账号不存在"})
            else:
                self._send(200, {"ok": res.get("ok"), "result": res})
        elif path == "/api/checkin_all":
            threading.Thread(target=checkin_all, daemon=True).start()
            self._send(200, {"ok": True})
        elif path == "/api/refresh_balance":
            threading.Thread(target=refresh_balance, daemon=True).start()
            self._send(200, {"ok": True})
        elif path == "/api/bulk":
            action = str(body.get("action") or "")
            raw_ids = body.get("ids")
            if not isinstance(raw_ids, list):
                self._send(400, {"error": "ids 必须是数组"})
                return
            sel = [str(x).strip() for x in raw_ids if str(x).strip()][:MAX_BULK]
            if not sel:
                self._send(400, {"error": "请先勾选账号"})
                return
            if action == "checkin":
                threading.Thread(target=checkin_all, args=(sel,), daemon=True).start()
                self._send(200, {"ok": True, "action": action, "accepted": len(sel)})
            elif action == "balance":
                threading.Thread(target=refresh_balance, args=(sel,), daemon=True).start()
                self._send(200, {"ok": True, "action": action, "accepted": len(sel)})
            elif action == "onboarding":
                self._send(200, dict(bulk_onboarding(sel), action=action))
            elif action == "export":
                accounts = bulk_export(sel)
                if not accounts:
                    self._send(404, {"error": "选中账号不存在"})
                    return
                self._send(200, {"ok": True, "action": action,
                                 "accounts": accounts, "total": len(accounts)})
            elif action == "delete":
                if not body.get("confirm"):
                    self._send(400, {"error": "删除操作需要二次确认"})
                    return
                removed = bulk_delete(sel)
                self._send(200, {"ok": True, "action": action, "removed": removed})
            else:
                self._send(400, {"error": "未知的批量操作：%s" % (action or "(空)")})
        elif path == "/api/settings":
            with LOCK:
                STORE.settings["auto_enabled"] = bool(body.get("auto_enabled"))
                STORE.settings["checkin_times"] = (body.get("checkin_times") or "08:30").strip()
                STORE.save()
            log("设置已保存：auto=%s times=%s" % (body.get("auto_enabled"), body.get("checkin_times")))
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})


def import_env_tokens():
    raw = os.environ.get("RACCOON_TOKENS", "").strip()
    if not raw:
        return
    parts = [p for chunk in raw.split("&") for p in chunk.splitlines() if p.strip()]
    existing = {a.token for a in STORE.accounts}
    for p in parts:
        seg = [s.strip() for s in p.split("|")]
        if len(seg) < 2:
            continue
        name, at = seg[0], seg[1]
        rt = seg[2] if len(seg) > 2 else ""
        org = seg[3] if len(seg) > 3 else ""
        if at and at not in existing:
            with LOCK:
                STORE.add(name, at, rt, org)
            log("环境变量导入账号：%s" % name)


def main():
    ensure_panel_credentials()
    # 已有账号统一用完整手机号作为名称，面板可用“脱敏”按钮隐藏第 4～7 位。
    names_changed = False
    for acc in STORE.accounts:
        if acc.phone and acc.name != acc.phone:
            acc.name = acc.phone
            names_changed = True
    if names_changed:
        STORE.save()
    if HOST not in ("127.0.0.1", "localhost", "::1") and not _panel_auth_enabled():
        log("警告：尚未在面板设置登录密码", "err")
    import_env_tokens()
    start_scheduler()
    log("小浣熊签到面板启动：http://%s:%d （账号 %d 个）" % (HOST, PORT, len(STORE.accounts)))
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        SCHED_STOP.set()
        srv.shutdown()


if __name__ == "__main__":
    main()
