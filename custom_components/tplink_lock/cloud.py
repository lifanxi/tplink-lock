"""TP-LINK cloud transport shared with the read-only Home Assistant integration."""

import base64
import hashlib
import hmac
import http.client
import json
from pathlib import Path
import ssl
import time
from urllib.parse import quote
import uuid


HOST = "n-wap-ipc.tplinkcloud.com.cn"
MESSAGE_HOST = "n-msg-ipc.tplinkcloud.com.cn"
LOGIN_PATH = "/biz/v1/secureLogin"
CA_FILE = Path(__file__).with_name("tplink-cloud-ca.pem")
APP_ACCESS_KEY = "8c55a4a7-c86e-45c7-bbf6-524363ca394b"
APP_SIGNING_KEY = "85cd4b2f-8c89-4927-b384-3e48ea55d4d6"
APP_TYPE = "SurveillanceSystem_Android"
TERMINAL_NAME = "sdk_gphone_x86_64"
CLIENT_INFO = {
    "appType": APP_TYPE,
    "ospf": "Android 13",
    "appVer": "5.16.5.2030",
    "netType": "wifi",
    "locale": "zh_CN",
    "model": TERMINAL_NAME,
}
SESSION_FIELDS = ("token", "refreshToken", "refreshTokenExpireTime", "email", "mobile", "realNameAuthTime")
TERMINAL_CHALLENGES = {-23024: False, -23027: True}
ERROR_MESSAGES = {
    -20104: "云端拒绝请求；此状态不能用于判断密码是否正确。",
    -20627: "账号需要实名认证，请在官方 TP-LINK 物联 App 完成后重试。",
    -23024: "新终端需要短信绑定验证。",
    -23027: "此终端需要短信验证。",
}


class CloudError(ValueError):
    def __init__(self, reply):
        self.code = reply["error_code"]
        super().__init__(f"业务码 {self.code}：{ERROR_MESSAGES.get(self.code, '云端拒绝请求。')}")


def authorization(path, extra_info, body, timestamp=None, nonce=None):
    timestamp = str(int(time.time()) if timestamp is None else timestamp)
    nonce = str(uuid.uuid4().int & 0x7fffffff) if nonce is None else str(nonce)
    body_hash = base64.b64encode(hashlib.md5(body).digest()).decode("ascii")
    canonical = "\n".join((path.removeprefix("/"), extra_info, body_hash, timestamp, nonce))
    signature = hmac.new(APP_SIGNING_KEY.encode(), canonical.encode(), hashlib.sha1).hexdigest()
    return f"Timestamp={timestamp},Nonce={nonce},AccessKey={APP_ACCESS_KEY},Signature={signature}"


def json_bytes(value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # Gson's HTML escaping changes the bytes covered by the signature.
    for char in "<>&='\u2028\u2029":
        text = text.replace(char, f"\\u{ord(char):04x}")
    return text.encode("utf-8")


def validate_terminal(terminal):
    if (not isinstance(terminal, str) or not terminal or len(terminal) > 128
            or not all(c.isascii() and (c.isalnum() or c in "-_") for c in terminal)):
        raise ValueError("终端标识格式错误。")
    return terminal


def client_query():
    # TPStringURLEncode uses lowercase escapes and %20, not +, for spaces.
    def encode(value):
        return "".join(chr(b) if chr(b).isascii() and (chr(b).isalnum() or chr(b) in "-._~")
                       else f"%{b:02x}" for b in value.encode("utf-8"))

    return "&".join(f"{key}={encode(value)}" for key, value in CLIENT_INFO.items() if value)


def request_cloud(path, params, terminal, token=None, *, service="cloud"):
    if service not in ("cloud", "message"):
        raise ValueError("不支持的云服务。")
    terminal = validate_terminal(terminal)
    body = json_bytes(params)
    extra_info = f"Term-Id={terminal}"
    if token is not None:
        if (not isinstance(token, str) or not token
                or any(ord(c) < 33 or ord(c) > 126 or c == "," for c in token)):
            raise ValueError("会话令牌格式错误。")
        path += "?token=" + quote(token, safe="")
        extra_info = f"Account-Token={token}," + extra_info
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "Connection": "keep-alive",
        "User-Agent": "TP-LINK_APP",
    }
    if service == "cloud":
        path += ("&" if "?" in path else "?") + client_query()
        headers["X-ExtraInfo"] = extra_info
        headers["X-Authorization"] = authorization(path, extra_info, body)
    elif token is None:
        raise ValueError("消息服务需要登录令牌。")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=str(CA_FILE))
    host = MESSAGE_HOST if service == "message" else HOST
    connection = http.client.HTTPSConnection(host, timeout=10, context=context)
    try:
        connection.request("POST", path, body, headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"服务器返回 HTTP {response.status}。")
        content = response.read(65537)
        if len(content) > 65536:
            raise ValueError("响应超过预期大小。")
        try:
            reply = json.loads(content)
        except (ValueError, UnicodeError):
            raise ValueError("服务器未返回可识别的 JSON。") from None
    finally:
        connection.close()
    if not isinstance(reply, dict):
        raise ValueError("响应不是 JSON 对象。")
    code = next((reply[k] for k in ("error_code", "errCode", "errorCode", "code") if k in reply), None)
    if type(code) is not int:
        raise ValueError("响应缺少可识别的业务状态码。")
    reply["error_code"] = code
    return reply


def request_login(account, password, terminal, terminal_bind_code="", terminal_name=TERMINAL_NAME,
                  old_terminal=None):
    terminal = validate_terminal(terminal)
    params = {
        "appType": APP_TYPE,
        "cloudPassword": password,
        "cloudUserName": account,
    }
    if old_terminal is not None:
        params["oldTerminalUUID"] = validate_terminal(old_terminal)
    params.update({
        "refreshTokenNeeded": True,
        "terminalBindCode": terminal_bind_code,
        "terminalName": terminal_name,
        "terminalUUID": terminal,
    })
    return request_cloud(LOGIN_PATH, params, terminal)


def successful_result(reply):
    if reply["error_code"]:
        raise CloudError(reply)
    result = reply.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("token"), str) or not result["token"]:
        raise ValueError("业务码为 0，但响应中没有可确认的会话令牌。")
    return result


def request_terminal_code(account, password, terminal, verify=False):
    method = "getMobileVC4TerminalVerify" if verify else "getMobileVC4TerminalBind"
    reply = request_cloud("/biz/v1/" + method, {
        "appType": APP_TYPE,
        "cloudPassword": password,
        "cloudUserName": account,
        "terminalUUID": terminal,
    }, terminal)
    if reply["error_code"]:
        raise CloudError(reply)
    return reply


def refresh_session(session):
    reply = request_cloud("/biz/v1/refreshToken", {
        "appType": APP_TYPE,
        "cloudUserName": session["cloudUserName"],
        "refreshToken": session["refreshToken"],
        "terminalUUID": session["terminalUUID"],
    }, session["terminalUUID"], token=session["token"])
    result = successful_result(reply)
    return {
        **session,
        **{k: result[k] for k in ("token", "refreshTokenExpireTime", "realNameAuthTime") if k in result},
        "loginTime": int(time.time()),
    }
