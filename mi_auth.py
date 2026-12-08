#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mi_auth.py —— 小米账号登录态管理（扫码一次，之后静默续期）

原理：
- 扫码登录一次，拿到长期有效的 passToken（以及 userId / cUserId / deviceId）；
- serviceToken 过期后，用 passToken 走 serviceLogin 两段式握手静默换新的，不需要再扫码；
- 凭据保存在同目录的 .mi_auth.json（含 passToken，注意保密）。

流程细节（来自对小爱客户端 service-token-manager 的复刻）：
  Phase1  GET account.xiaomi.com/pass/serviceLogin?...&sid=i.mi.com&_json=true
          Cookie: passToken; userId; cUserId; deviceId; uDevId; uLocale; pass_ua
          → { code, location, ssecurity, nonce, cUserId }
  Phase2  GET {location}&clientSign=<urlenc(base64(sha1("nonce=<n>&<ssec>")))>
          → Set-Cookie: serviceToken

一般不直接调用本文件，用 mi_login.py。
"""

import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

CACHE_PATH = Path(__file__).resolve().with_name(".mi_auth.json")
ACCOUNT_HOST = "https://account.xiaomi.com"
SID = "i.mi.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

AUTH_COOKIE_NAMES = {
    "serviceToken", "passToken", "userId", "cUserId", "deviceId",
    "pass_ua", "uLocale", "cUserStatus", "ssecurity",
}


class NeedLogin(RuntimeError):
    """需要用户扫码登录。"""


# --------------------------------------------------------------------------
# 缓存
# --------------------------------------------------------------------------

def load_cookies() -> dict:
    cookies = {}
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        cookies.update(data.get("cookies") or {})
    except Exception:
        pass

    # 环境变量只补充缺失项：缓存里的凭据更新，优先使用缓存
    for name, env in (
        ("serviceToken", "MI_SERVICE_TOKEN"),
        ("passToken", "MI_PASS_TOKEN"),
        ("userId", "MI_USER_ID"),
        ("cUserId", "MI_CUSER_ID"),
    ):
        value = os.environ.get(env, "").strip()
        if value and not cookies.get(name):
            cookies[name] = value
    return cookies


def save_cookies(cookies: dict):
    cleaned = {k: v for k, v in cookies.items() if v}
    payload = {"cookies": cleaned, "updated": int(time.time())}
    CACHE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    try:
        os.chmod(CACHE_PATH, 0o600)
    except Exception:
        pass


def cookie_header_from(cookies: dict) -> str:
    token = cookies.get("serviceToken")
    parts = [f"serviceToken={token}"] if token else []
    for name in ("userId", "cUserId"):
        if cookies.get(name):
            parts.append(f"{name}={cookies[name]}")
    return "; ".join(parts)


def get_cookie_header() -> str:
    return cookie_header_from(load_cookies())


# --------------------------------------------------------------------------
# HTTP / Cookie 工具
# --------------------------------------------------------------------------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _opener():
    return urllib.request.build_opener(_NoRedirect)


def _request(url: str, cookie: str = None, timeout: int = 30):
    """GET 请求，不跟随跳转，也不因 4xx/5xx 抛异常。

    返回 (status, body, headers)。status=0 表示网络层失败。
    """
    headers = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if cookie:
        headers["Cookie"] = cookie
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _opener().open(request, timeout=timeout) as response:
            return (response.status,
                    response.read().decode("utf-8", "replace"),
                    response.headers)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        return exc.code, body, exc.headers
    except Exception as exc:
        return 0, f"<{type(exc).__name__}: {exc}>", {}


def parse_json(raw: str) -> dict:
    text = (raw or "").strip()
    if "&&&START&&&" in text:
        text = text.split("&&&START&&&", 1)[1]
    return json.loads(text)


def _raw_int(raw: str, key: str) -> str:
    """从 JSON 原文里抠整数，避免 json.loads 把 int64 变成 float 丢精度。"""
    match = re.search(r'"%s"\s*:\s*(\d+)' % re.escape(key), raw or "")
    return match.group(1) if match else ""


def _set_cookies(headers) -> dict:
    out = {}
    try:
        raw = headers.get_all("Set-Cookie") or []
    except Exception:
        raw = []
    for item in raw:
        head = item.split(";", 1)[0].strip()
        if "=" in head:
            name, value = head.split("=", 1)
            name, value = name.strip(), value.strip()
            if name and value:
                out[name] = value
    return out


def _pick_service_token(cookies: dict) -> str:
    for name, value in cookies.items():
        if value and (name == "serviceToken" or name.endswith("_serviceToken")):
            return value
    return ""


def _absorb(cookies: dict, incoming: dict):
    """把登录响应里的 cookie 合并进缓存；xxx_serviceToken 统一成 serviceToken。"""
    for name, value in incoming.items():
        if not value:
            continue
        if name == "serviceToken" or name.endswith("_serviceToken"):
            cookies["serviceToken"] = value
        elif name in AUTH_COOKIE_NAMES:
            cookies[name] = value


# --------------------------------------------------------------------------
# 设备标识（Phase1 里必须和 passToken 配对，否则 serviceLogin 报 20014）
# --------------------------------------------------------------------------

_DEVICE_ID_CACHE = ""


def _machine_id() -> str:
    for cmd in (
        ["wmic", "bios", "get", "serialnumber"],
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "(Get-CimInstance -ClassName Win32_BIOS).SerialNumber"],
    ):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 errors="replace", timeout=15).stdout
            for line in out.splitlines():
                line = line.strip()
                if line and not re.match(r"^serialnumber$", line, re.I):
                    return line
        except Exception:
            continue
    return ""


def device_id() -> str:
    global _DEVICE_ID_CACHE
    if _DEVICE_ID_CACHE:
        return _DEVICE_ID_CACHE
    machine = _machine_id()
    _DEVICE_ID_CACHE = ("pc_" + hashlib.md5(machine.encode("utf-8")).hexdigest()
                        if machine and len(machine) >= 4 else "pc_probe")
    return _DEVICE_ID_CACHE


def _udevid(user_id: str, dev_id: str) -> str:
    return base64.b64encode(
        hashlib.sha1(f"{user_id}{dev_id}".encode()).digest()
    ).decode()


# --------------------------------------------------------------------------
# 静默续期
# --------------------------------------------------------------------------

def refresh(cookies: dict = None) -> dict:
    """用 passToken 换新的 serviceToken，并写入缓存。"""
    cookies = dict(cookies or load_cookies())
    pass_token = cookies.get("passToken")
    if not pass_token:
        raise NeedLogin("没有 passToken，请先运行：python mi_login.py")

    user_id = str(cookies.get("userId") or "")
    c_user_id = cookies.get("cUserId") or ""
    dev_id = cookies.get("deviceId") or device_id()

    parts = [f"passToken={pass_token}"]
    if user_id:
        parts.append(f"userId={user_id}")
    if c_user_id:
        parts.append(f"cUserId={c_user_id}")
    parts.append(f"deviceId={dev_id}")
    if user_id:
        parts.append(f"uDevId={_udevid(user_id, dev_id)}")
    parts.append("uLocale=zh_CN")
    parts.append("pass_ua=pc")
    phase1_cookie = "; ".join(parts)

    url1 = (f"{ACCOUNT_HOST}/pass/serviceLogin"
            f"?_locale=zh_CN&_snsNone=true&sid={SID}&_json=true")
    status, body, headers = _request(url1, cookie=phase1_cookie, timeout=30)
    if status == 0:
        raise NeedLogin(f"续期请求失败：{body}")
    try:
        data = parse_json(body)
    except ValueError:
        raise NeedLogin(f"续期返回的不是 JSON（HTTP {status}）") from None

    code = data.get("code")
    if code != 0 or not data.get("location"):
        raise NeedLogin(
            "passToken 已失效，请重新运行：python mi_login.py"
            f"（serviceLogin code={code} {data.get('desc', '')}）"
        )

    location = data["location"].replace("\\/", "/")
    ssecurity = data.get("ssecurity", "") or ""
    nonce = _raw_int(body, "nonce") or str(data.get("nonce", ""))

    incoming = _set_cookies(headers)
    c_user_id = incoming.get("cUserId") or data.get("cUserId") or c_user_id

    # Phase2：带 clientSign，否则拿不到 serviceToken
    url2 = location
    if nonce:
        raw_sign = f"nonce={nonce}" + (f"&{ssecurity}" if ssecurity else "")
        sign = base64.b64encode(
            hashlib.sha1(raw_sign.encode()).digest()
        ).decode()
        sep = "&" if "?" in url2 else "?"
        url2 = f"{url2}{sep}clientSign={urllib.parse.quote(sign, safe='')}"

    status2, body2, headers2 = _request(url2, timeout=30)
    token = _pick_service_token(_set_cookies(headers2))
    if not token:
        raise NeedLogin(
            f"续期失败：没有拿到 serviceToken（HTTP {status2}，"
            f"返回 {body2[:120]!r}）"
        )

    cookies["serviceToken"] = token
    cookies["passToken"] = pass_token
    cookies["deviceId"] = dev_id
    if ssecurity:
        cookies["ssecurity"] = ssecurity
    if c_user_id:
        cookies["cUserId"] = c_user_id
    _absorb(cookies, incoming)
    save_cookies(cookies)
    return cookies


# --------------------------------------------------------------------------
# 扫码登录
# --------------------------------------------------------------------------

def start_qr(timeout: int = 300):
    """申请一个登录二维码，返回 (登录数据, None, None)。

    第二个/第三个返回值是为了兼容旧调用，实际不再使用 cookie jar。
    """
    url = f"{ACCOUNT_HOST}/longPolling/loginUrl?sid={SID}&_json=true"
    status, body, _ = _request(url, timeout=25)
    if status == 0:
        raise NeedLogin(f"获取二维码失败：{body}")
    try:
        data = parse_json(body)
    except ValueError:
        raise NeedLogin(f"获取二维码失败（HTTP {status}）") from None
    if data.get("code") != 0 or not data.get("qr"):
        raise NeedLogin(f"获取二维码失败：{data}")
    data.setdefault("timeout", timeout)
    return data, None, None


def download_qr(qr_url: str, path: Path = None, opener=None) -> Path:
    path = Path(path or (Path(tempfile.gettempdir()) / "mi_login_qr.png"))
    request = urllib.request.Request(qr_url, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=25) as response:
        path.write_bytes(response.read())
    return path


def poll_login(lp_url: str, timeout: int = 300) -> dict:
    """长轮询等待扫码确认，返回完整登录数据（含 passToken / location）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        remaining = int(deadline - time.time())
        if remaining <= 0:
            break
        status, body, _ = _request(lp_url, timeout=min(40, max(5, remaining)))
        if status == 200 and body.strip():
            try:
                data = parse_json(body)
            except ValueError:
                data = None
            if data and data.get("location"):
                return data
        time.sleep(1)
    raise NeedLogin("二维码已过期，请重新运行：python mi_login.py")


def _follow_location(location: str, cookies: dict) -> dict:
    """跟随登录跳转，收集 Set-Cookie；401 也照样读响应头。"""
    url = (location or "").replace("\\/", "/")
    collected = {}
    for _ in range(5):
        if not url:
            break
        status, _body, headers = _request(url, timeout=25)
        incoming = _set_cookies(headers)
        _absorb(collected, incoming)
        if status in (301, 302, 303, 307, 308) and headers.get("Location"):
            url = urllib.parse.urljoin(url, headers.get("Location"))
            continue
        break
    _absorb(cookies, collected)
    return collected


def qr_login(open_image: bool = True, timeout: int = 300) -> dict:
    data, _jar, _opener_unused = start_qr(timeout=timeout)
    qr_path = download_qr(data["qr"])

    print(f"二维码已保存：{qr_path}")
    print("如果图片没有自动打开，请手动打开它，用小米手机扫码。")
    print(f"登录链接：{data['loginUrl']}")
    if open_image:
        try:
            os.startfile(str(qr_path))  # Windows
        except Exception:
            pass

    print("等待扫码确认……")
    result = poll_login(data["lp"], timeout=int(data.get("timeout", timeout)))

    cookies = {}
    for name in ("passToken", "userId", "cUserId", "ssecurity"):
        if result.get(name):
            cookies[name] = str(result[name])

    # 扫码回调里的 location 会下发 serviceToken
    collected = _follow_location(result.get("location", ""), cookies)
    print(f"扫码回调返回字段：{', '.join(sorted(cookies)) or '无'}")
    if not cookies.get("serviceToken"):
        print("回调没有直接下发 serviceToken，尝试用 passToken 静默换取……")
        # 兜底：用刚拿到的 passToken 走一次静默续期
        cookies = refresh(cookies)

    if not cookies.get("serviceToken"):
        raise NeedLogin("扫码成功但没有拿到登录凭据，请重试")

    save_cookies(cookies)
    return cookies
