#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
禅道 Bug Webhook 中继：接收禅道 POST → 查 Bug API → 按 account 过滤 → 推送到对应飞书群。

account 与飞书 Webhook 映射见 account-feishu-map.json（可手动追加推送人）。
依赖：Python 3.6+ 标准库，无 pip 包。
"""
import http.cookiejar
import json
import logging
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from http.server import ThreadingHTTPServer
except ImportError:
    class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
        daemon_threads = True

SCRIPT_DIR = Path(__file__).resolve().parent


def setup_logging() -> logging.Logger:
    level_name = os.environ.get("LOG_LEVEL", "INFO").strip().upper()
    level = getattr(logging, level_name, logging.INFO)

    log_file = os.environ.get("LOG_FILE", "").strip()
    if not log_file:
        log_file = str(SCRIPT_DIR / "logs" / "zentao-bug-feishu.log")

    log_path = Path(log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    logger = logging.getLogger("zentao-feishu")
    logger.setLevel(level)
    logger.handlers.clear()

    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    logger.addHandler(stream)

    max_bytes = int(os.environ.get("LOG_MAX_BYTES", str(10 * 1024 * 1024)))
    backup_count = int(os.environ.get("LOG_BACKUP_COUNT", "5"))
    file_handler = RotatingFileHandler(
        str(log_path),
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    logger.info("日志已启用 level=%s file=%s", level_name, log_path)
    return logger


log = setup_logging()

SEVERITY_LABEL = {1: "致命", 2: "严重", 3: "一般", 4: "提示"}

# 无映射文件时不使用内置密钥；请配置 account-feishu-map.json（见 .example）
DEFAULT_ACCOUNT_FEISHU_MAP: Dict[str, str] = {}


def env_bool(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


class ZenTaoClient:
    """
    禅道 Bug 查询。对齐 zentao-notify 的 API 策略：
    - REST v1: POST /api.php/v1/tokens，GET /api.php/v1/bugs/{id}（21.7.6）
    - Legacy: GET index.php?m=api&f=getSessionID → POST index.php?m=user&f=login → GET bug view
    """

    def __init__(self, base_url: str, account: str, password: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.account = account
        self.password = password
        self._token: Optional[str] = None
        self._session_name: str = "zentaosid"
        self._session_id: Optional[str] = None
        self._logged_in = False
        self._api_mode = os.environ.get("ZENTAO_API_MODE", "auto").strip().lower()
        self._use_legacy = env_bool("ZENTAO_USE_LEGACY_API", False)
        self._resolved_mode: Optional[str] = None
        self._cookie_jar = http.cookiejar.CookieJar()
        ctx = ssl.create_default_context()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookie_jar),
            urllib.request.HTTPSHandler(context=ctx),
        )

    def _mode_chain(self) -> List[str]:
        if self._resolved_mode:
            return [self._resolved_mode]
        if self._use_legacy or self._api_mode == "legacy":
            return ["legacy"]
        if self._api_mode == "rest":
            return ["rest"]
        if self._api_mode == "legacy":
            return ["legacy"]
        return ["rest", "legacy"]

    def _request(
        self,
        method: str,
        path: str,
        json_body: Optional[Dict[str, Any]] = None,
        form_body: Optional[Dict[str, str]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Any:
        url = self.base_url + path
        log.debug("禅道 API %s %s", method, url)
        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        data = None
        if json_body is not None:
            req_headers["Content-Type"] = "application/json"
            data = json.dumps(json_body).encode("utf-8")
        elif form_body is not None:
            req_headers["Content-Type"] = "application/x-www-form-urlencoded"
            data = urllib.parse.urlencode(form_body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
        try:
            with self._opener.open(req, timeout=15) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                if not raw:
                    return {}
                return json.loads(raw)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace")[:500]
            log.error("禅道 API 失败 %s %s -> HTTP %s %s", method, path, e.code, detail)
            raise RuntimeError("HTTP %s %s: %s" % (e.code, path, detail)) from e
        except json.JSONDecodeError as e:
            raise RuntimeError("JSON 解析失败 %s: %s" % (path, str(e))) from e

    @staticmethod
    def _extract_bug(resp: Any, bug_id: int) -> Dict[str, Any]:
        if not isinstance(resp, dict):
            raise RuntimeError("Bug %s 响应不是 JSON 对象: %s" % (bug_id, resp))
        if isinstance(resp.get("bug"), dict):
            return resp["bug"]
        for key in ("data", "result"):
            block = resp.get(key)
            if isinstance(block, dict):
                if isinstance(block.get("bug"), dict):
                    return block["bug"]
                if block.get("id") or block.get("title") or block.get("assignedTo"):
                    return block
        if resp.get("id") or resp.get("title"):
            return resp
        raise RuntimeError("Bug %s 响应中未找到 bug 字段: %s" % (bug_id, resp))

    def _legacy_login(self) -> None:
        if self._logged_in:
            return
        resp = self._request("GET", "/index.php?m=api&f=getSessionID&t=json")
        if resp.get("status") != "success":
            raise RuntimeError("getSessionID 失败: %s" % resp)
        inner = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        self._session_name = inner.get("sessionName") or "zentaosid"
        self._session_id = inner.get("sessionID")
        if not self._session_id:
            raise RuntimeError("getSessionID 未返回 sessionID: %s" % resp)
        self._cookie_jar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=self._session_name,
                value=self._session_id,
                port=None,
                port_specified=False,
                domain="",
                domain_specified=False,
                domain_initial_dot=False,
                path="/",
                path_specified=True,
                secure=False,
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": None},
                rfc2109=False,
            )
        )
        login = self._request(
            "POST",
            "/index.php?m=user&f=login&t=json",
            form_body={"account": self.account, "password": self.password},
        )
        if login.get("status") in ("fail", 0) or login.get("status") == "failed":
            raise RuntimeError("禅道登录失败: %s" % login)
        self._logged_in = True
        log.info("禅道 Legacy Session 登录成功 account=%s base=%s", self.account, self.base_url)

    def _legacy_get_bug(self, bug_id: int) -> Dict[str, Any]:
        self._legacy_login()
        params = urllib.parse.urlencode(
            {"m": "bug", "f": "view", "bugID": str(bug_id), "t": "json"}
        )
        resp = self._request("GET", "/index.php?" + params)
        return self._extract_bug(resp, bug_id)

    def _rest_login(self) -> None:
        if self._token:
            return
        resp = self._request(
            "POST",
            "/api.php/v1/tokens",
            json_body={"account": self.account, "password": self.password},
        )
        if isinstance(resp, dict) and resp.get("error"):
            raise RuntimeError("REST v1 登录失败: %s" % resp.get("error"))
        token = resp.get("token") if isinstance(resp, dict) else None
        if not token:
            raise RuntimeError("REST v1 无 token: %s" % resp)
        self._token = token
        log.info("禅道 REST v1 Token 已获取 account=%s", self.account)

    def _rest_get_bug(self, bug_id: int) -> Dict[str, Any]:
        self._rest_login()
        try:
            resp = self._request(
                "GET",
                "/api.php/v1/bugs/%s" % bug_id,
                headers={"Token": self._token},
            )
        except RuntimeError as e:
            if "401" in str(e):
                self._token = None
                return self._rest_get_bug(bug_id)
            raise
        if isinstance(resp, dict) and resp.get("error"):
            raise RuntimeError("REST v1 查询 Bug 失败: %s" % resp.get("error"))
        return self._extract_bug(resp, bug_id)

    def get_bug(self, bug_id: int) -> Dict[str, Any]:
        log.info("查询 Bug 详情 bug_id=%s api_mode=%s base=%s", bug_id, self._api_mode, self.base_url)
        errors: List[str] = []
        for mode in self._mode_chain():
            self._token = None
            self._logged_in = False
            self._cookie_jar.clear()
            try:
                if mode == "rest":
                    bug = self._rest_get_bug(bug_id)
                else:
                    bug = self._legacy_get_bug(bug_id)
                self._resolved_mode = mode
                log.info("禅道 Bug 查询成功 mode=%s bug_id=%s", mode, bug_id)
                log.info(
                    "Bug #%s title=%r status=%s assignedTo=%s openedBy=%s resolvedBy=%s mailto=%s",
                    bug_id,
                    bug.get("title"),
                    bug.get("status"),
                    bug.get("assignedTo"),
                    bug.get("openedBy"),
                    bug.get("resolvedBy"),
                    bug.get("mailto"),
                )
                log.debug("Bug #%s 完整详情: %s", bug_id, json.dumps(bug, ensure_ascii=False)[:2000])
                return bug
            except RuntimeError as e:
                msg = str(e)[:160]
                errors.append("%s: %s" % (mode, msg))
                if self._api_mode not in ("auto", "") and not self._use_legacy:
                    raise
                log.warning("禅道 API 模式 %s 失败: %s", mode, msg)
        raise RuntimeError("禅道 API 全部失败 (%s)" % " | ".join(errors))


def send_feishu_text(webhook_url: str, text: str, notify_account: str) -> None:
    masked = webhook_url[:60] + "..." if len(webhook_url) > 60 else webhook_url
    log.info("推送飞书 account=%s webhook=%s 字数=%d", notify_account, masked, len(text))
    log.debug("飞书消息正文:\n%s", text)
    payload = json.dumps(
        {"msg_type": "text", "content": {"text": text}},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw) if raw else {}
        if isinstance(data, dict) and data.get("code") not in (None, 0):
            log.error("飞书返回异常 account=%s resp=%s", notify_account, raw[:500])
            raise RuntimeError(f"飞书返回异常: {raw[:500]}")
        log.info("飞书推送成功 account=%s resp=%s", notify_account, raw[:200])


def parse_mailto(mailto: Any) -> Set[str]:
    if not mailto:
        return set()
    if isinstance(mailto, list):
        return {str(x).strip() for x in mailto if str(x).strip()}
    return {x.strip() for x in str(mailto).split(",") if x.strip()}


def account_field_value(val: Any) -> str:
    if isinstance(val, dict):
        return str(val.get("account") or val.get("realname") or "").strip()
    return str(val or "").strip()


def format_user_display(val: Any) -> str:
    if val is None or val == "":
        return "-"
    if isinstance(val, dict):
        realname = str(val.get("realname") or "").strip()
        account = str(val.get("account") or "").strip()
        if realname and account:
            return "%s (%s)" % (realname, account)
        return realname or account or "-"
    s = str(val).strip()
    return s if s else "-"


def format_label(val: Any) -> str:
    if val is None or val == "":
        return "-"
    if isinstance(val, dict):
        return str(val.get("name") or val.get("title") or val.get("id") or "-")
    return str(val).strip() or "-"


def field_hit(bug: Dict[str, Any], field: str, account: str) -> bool:
    return account_field_value(bug.get(field)) == account


def related_reasons(bug: Dict[str, Any], actor: str, account: str) -> List[str]:
    reasons: List[str] = []
    if env_bool("MATCH_ASSIGNED", True) and field_hit(bug, "assignedTo", account):
        reasons.append("assignedTo")
    if env_bool("MATCH_OPENED", True) and field_hit(bug, "openedBy", account):
        reasons.append("openedBy")
    if env_bool("MATCH_RESOLVED", True) and field_hit(bug, "resolvedBy", account):
        reasons.append("resolvedBy")
    if env_bool("MATCH_CLOSED", True) and field_hit(bug, "closedBy", account):
        reasons.append("closedBy")
    if env_bool("MATCH_LAST_EDITED", True) and field_hit(bug, "lastEditedBy", account):
        reasons.append("lastEditedBy")
    if env_bool("MATCH_MAILTO", True) and account in parse_mailto(bug.get("mailto")):
        reasons.append("mailto")
    if env_bool("MATCH_ACTOR", True) and actor.strip() == account:
        reasons.append("actor")
    return reasons


def account_is_related(bug: Dict[str, Any], actor: str, account: str) -> bool:
    """判断 Bug 是否与指定禅道 account 有关（默认尽量全覆盖）。"""
    return bool(related_reasons(bug, actor, account))


def find_recipients(
    bug: Dict[str, Any],
    actor: str,
    account_map: Dict[str, str],
) -> List[Tuple[str, str]]:
    """返回需推送的 (account, webhook) 列表；同一 webhook 只保留一次。"""
    seen_webhooks: Set[str] = set()
    result: List[Tuple[str, str]] = []
    for account, webhook in account_map.items():
        webhook = webhook.strip()
        if not webhook or "请替换" in webhook or webhook.endswith("/hook/"):
            log.debug("账号 %s 跳过: webhook 未配置", account)
            continue
        reasons = related_reasons(bug, actor, account)
        if not reasons:
            log.info("账号 %s 未命中 actor=%s", account, actor)
            continue
        log.info("账号 %s 命中 原因=%s", account, ",".join(reasons))
        if webhook in seen_webhooks:
            log.info("账号 %s 命中，webhook 已推送给同群，跳过重复", account)
            continue
        seen_webhooks.add(webhook)
        result.append((account, webhook))
    return result


def passes_severity(bug: Dict[str, Any]) -> bool:
    raw = os.environ.get("MIN_SEVERITY", "").strip()
    if not raw:
        return True
    try:
        limit = int(raw)
    except ValueError:
        return True
    try:
        sev = int(bug.get("severity") or 99)
    except (TypeError, ValueError):
        return True
    return sev <= limit


def format_message(hook: Dict[str, Any], bug: Dict[str, Any], notify_account: str) -> str:
    sev = bug.get("severity")
    try:
        sev_label = SEVERITY_LABEL.get(int(sev), str(sev))
    except (TypeError, ValueError):
        sev_label = str(sev)
    action = hook.get("action") or "unknown"
    title = bug.get("title") or hook.get("text") or ""
    bug_id = hook.get("objectID") or bug.get("id") or ""
    lines = [
        "【禅道 Bug 提醒 · %s】" % notify_account,
        "动作: %s" % action,
        "Bug #%s | %s" % (bug_id, title),
        "产品: %s" % (format_label(hook.get("product")) if hook.get("product") else format_label(bug.get("productName") or bug.get("product"))),
        "项目: %s" % (format_label(hook.get("project")) if hook.get("project") else format_label(bug.get("projectName") or bug.get("project"))),
        "严重程度: %s | 优先级: %s" % (sev_label, bug.get("pri", "-")),
        "指派: %s | 创建: %s" % (format_user_display(bug.get("assignedTo")), format_user_display(bug.get("openedBy"))),
        "操作人: %s | 时间: %s" % (hook.get("actor") or "-", hook.get("date") or "-"),
    ]
    if bug_id and CFG.zentao_base:
        lines.append("链接: %s/bug-view-%s.html" % (CFG.zentao_base.rstrip("/"), bug_id))
    if hook.get("comment"):
        lines.append("备注: %s" % hook["comment"])
    if hook.get("text"):
        lines.append(str(hook["text"]))
    return "\n".join(lines)


def load_account_feishu_map() -> Dict[str, str]:
    """加载 account → 飞书 webhook 映射（一人一群）。仅从 json 文件读取，无内置密钥。"""
    merged = dict(DEFAULT_ACCOUNT_FEISHU_MAP)
    map_file = os.environ.get("ACCOUNT_FEISHU_MAP_FILE", "account-feishu-map.json").strip()
    path = Path(map_file)
    if not path.is_absolute():
        path = SCRIPT_DIR / path
    if path.is_file():
        with path.open("r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"{path} 必须是 JSON 对象 {{account: webhook_url}}")
        for account, webhook in data.items():
            if isinstance(webhook, str):
                merged[str(account).strip()] = webhook.strip()
            elif isinstance(webhook, dict) and webhook.get("webhook"):
                merged[str(account).strip()] = str(webhook["webhook"]).strip()
        log.debug("已加载映射文件 %s，共 %d 人: %s", path, len(merged), ",".join(sorted(merged.keys())))
    else:
        log.warning("未找到映射文件 %s，请从 account-feishu-map.json.example 复制并配置", path)
    return merged


class Config:
    def __init__(self) -> None:
        self.zentao_base = os.environ.get("ZENTAO_BASE_URL", "").strip()
        self.zentao_account = os.environ.get("ZENTAO_ACCOUNT", "").strip()
        self.zentao_password = os.environ.get("ZENTAO_PASSWORD", "").strip()
        self.account_map = load_account_feishu_map()
        self.hook_path = os.environ.get("HOOK_PATH", "/zentao/hook").strip() or "/zentao/hook"
        if not self.hook_path.startswith("/"):
            self.hook_path = "/" + self.hook_path

    def validate(self) -> List[str]:
        errs: List[str] = []
        if not self.zentao_base:
            errs.append("缺少 ZENTAO_BASE_URL")
        if not self.zentao_account:
            errs.append("缺少 ZENTAO_ACCOUNT")
        if not self.zentao_password:
            errs.append("缺少 ZENTAO_PASSWORD")
        if not self.account_map:
            errs.append("account-feishu-map 为空")
        valid = [
            acc
            for acc, url in self.account_map.items()
            if url.strip() and "请替换" not in url and not url.rstrip("/").endswith("/hook")
        ]
        if not valid:
            errs.append("account-feishu-map 中无有效 webhook（请替换占位 URL）")
        return errs


CFG = Config()
ZENTAO = ZenTaoClient(CFG.zentao_base, CFG.zentao_account, CFG.zentao_password)


def normalize_webhook_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    禅道自定义 Webhook 有时只发 {text: \"...bug-view-2743.html...\"}，从 text 解析 Bug ID。
    """
    if str(payload.get("objectType") or "").lower() == "bug" and payload.get("objectID"):
        return payload

    text = str(payload.get("text") or "").strip()
    if not text:
        return payload

    bug_id = None
    m = re.search(r"bug-view-(\d+)\.html", text, re.I)
    if m:
        bug_id = int(m.group(1))
    else:
        m2 = re.search(r"#(\d+)::", text)
        if m2:
            bug_id = int(m2.group(1))

    if not bug_id:
        log.info("text 中未解析到 Bug ID，跳过")
        return payload

    normalized = dict(payload)
    normalized["objectType"] = "bug"
    normalized["objectID"] = bug_id

    if "指派" in text:
        normalized.setdefault("action", "assigned")
    elif "创建" in text or "提交" in text:
        normalized.setdefault("action", "opened")
    elif "解决" in text:
        normalized.setdefault("action", "resolved")
    elif "关闭" in text:
        normalized.setdefault("action", "closed")
    else:
        normalized.setdefault("action", "updated")

    actor_m = re.match(r"^(.+?)(指派|创建|提交|解决|关闭|编辑)了", text)
    if actor_m:
        normalized.setdefault("actor", actor_m.group(1).strip())

    log.info(
        "从 text 解析 webhook bug_id=%s action=%s actor=%s",
        bug_id,
        normalized.get("action"),
        normalized.get("actor"),
    )
    return normalized


def handle_zentao_hook(payload: Dict[str, Any]) -> str:
    payload = normalize_webhook_payload(payload)
    log.info(
        "收到禅道 Webhook objectType=%s objectID=%s action=%s actor=%s product=%s project=%s",
        payload.get("objectType"),
        payload.get("objectID"),
        payload.get("action"),
        payload.get("actor"),
        payload.get("product"),
        payload.get("project"),
    )
    log.debug("禅道 Webhook 原始 payload: %s", json.dumps(payload, ensure_ascii=False))

    object_type = str(payload.get("objectType") or "").lower()
    if object_type != "bug":
        log.info("跳过非 Bug: objectType=%s", object_type)
        return "skipped:not_bug"

    try:
        bug_id = int(payload.get("objectID"))
    except (TypeError, ValueError):
        log.warning("无效 objectID: %s", payload.get("objectID"))
        return "skipped:bad_id"

    bug = ZENTAO.get_bug(bug_id)
    actor = str(payload.get("actor") or "")

    if not passes_severity(bug):
        log.info("跳过 Bug #%s: severity=%s 不满足 MIN_SEVERITY", bug_id, bug.get("severity"))
        return "skipped:severity"

    account_map = load_account_feishu_map()
    log.debug("当前推送映射账号: %s", ",".join(sorted(account_map.keys())))
    recipients = find_recipients(bug, actor, account_map)
    if not recipients:
        log.info(
            "跳过 Bug #%s: 无账号命中 assignedTo=%s openedBy=%s resolvedBy=%s mailto=%s actor=%s",
            bug_id,
            bug.get("assignedTo"),
            bug.get("openedBy"),
            bug.get("resolvedBy"),
            bug.get("mailto"),
            actor,
        )
        return "skipped:not_related"

    sent = 0
    for account, webhook in recipients:
        msg = format_message(payload, bug, account)
        send_feishu_text(webhook, msg, account)
        sent += 1
        log.info("完成推送 Bug #%s → %s action=%s", bug_id, account, payload.get("action"))

    log.info("处理结束 Bug #%s result=ok sent=%d", bug_id, sent)
    return f"ok:sent={sent}"


class HookHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("%s - %s", self.address_string(), fmt % args)

    def _send(self, code: int, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path in ("/", "/health", CFG.hook_path + "/health"):
            self._send(200, "ok")
            return
        self._send(404, "not found")

    def do_POST(self) -> None:
        if self.path != CFG.hook_path:
            self._send(404, "not found")
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8", errors="replace")
        log.info("HTTP POST %s from=%s bytes=%d", self.path, self.address_string(), length)
        log.debug("HTTP 原始 body: %s", raw[:4000])
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            log.warning("JSON 解析失败: %s", raw[:200])
            self._send(200, "bad json")
            return
        try:
            result = handle_zentao_hook(payload)
            log.info("HTTP 响应 200 result=%s", result)
            self._send(200, result)
        except Exception as e:
            log.exception("处理失败 Bug hook: %s", e)
            self._send(200, "error logged")


def main() -> None:
    errs = CFG.validate()
    if errs:
        for e in errs:
            log.error("配置错误: %s", e)
        raise SystemExit(1)

    host = os.environ.get("LISTEN_HOST", "0.0.0.0")
    port = int(os.environ.get("LISTEN_PORT", "9981"))
    server = ThreadingHTTPServer((host, port), HookHandler)
    accounts = ", ".join(sorted(CFG.account_map.keys()))
    log.info(
        "服务启动 zentao=%s api_account=%s listen=http://%s:%s%s accounts=[%s]",
        CFG.zentao_base,
        CFG.zentao_account,
        host,
        port,
        CFG.hook_path,
        accounts,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("退出")
        server.shutdown()


if __name__ == "__main__":
    main()
