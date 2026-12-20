import logging
import random
import time
from typing import Any, Literal
import uuid

from curl_cffi import requests
from curl_cffi.requests.exceptions import ConnectionError, RequestException, Timeout
from pydantic import ValidationError

from . import settings
from .models import SealType, SignRewardListResponse

HEADERS = {
    "accept": "application/json, text/plain, */*",
    "cache-control": "no-cache",
    "pragma": "no-cache",
    "Referer": "https://ff14risingstones.web.sdo.com/",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "User-Agent": settings.input_user_agent,
    "Cookie": settings.input_cookie,
}

# Keep the two sign-in codes accepted by the original script.
SUCCESS_CODES = frozenset({10000})
SIGN_IN_CODES = SUCCESS_CODES | {10001}
RETRYABLE_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504, 522, 524})


class APIError(RuntimeError):
    """An API request failed after any applicable retries."""


def _safe_message(value: Any) -> str:
    message = str(value).replace("\r", " ").replace("\n", " ")
    # Never include the configured credentials in an API error message.
    for secret in (settings.input_cookie, settings.input_user_agent):
        if secret:
            message = message.replace(secret, "[redacted]")
    for cookie in settings.input_cookie.split(";"):
        _, separator, value = cookie.strip().partition("=")
        if separator and value:
            message = message.replace(value, "[redacted]")
    return message[:200]


def _http_error_reason(response: requests.Response) -> str:
    details = [f"HTTP {response.status_code}"]
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        code = payload.get("code")
        if isinstance(code, (int, str)) and not isinstance(code, bool):
            details.append(f"业务状态码 {_safe_message(code)}")
        message = payload.get("msg")
        if isinstance(message, str) and message:
            details.append(_safe_message(message))
    # Only selected diagnostic fields are logged. Never dump headers or bodies.
    for header in ("Server", "EO-LOG-UUID", "CF-Ray"):
        value = response.headers.get(header)
        if value:
            details.append(f"{header}={_safe_message(value)}")
    return "，".join(details)


def _business_code(payload: dict[str, Any], path: str) -> int:
    code = payload.get("code")
    if isinstance(code, bool) or not isinstance(code, (int, str)):
        raise APIError(f"{path} 返回的业务状态码缺失或格式错误")
    try:
        return int(code)
    except ValueError:
        raise APIError(f"{path} 返回的业务状态码格式错误") from None


def _request_json(
    method: Literal["GET", "POST"],
    path: str,
    *,
    accepted_codes: frozenset[int] = SUCCESS_CODES,
    retry_safe: bool = False,
    **kwargs: Any,
) -> dict[str, Any]:
    """Retry transient failures without logging headers or response bodies.

    Sign-in and reward requests operate on a daily sign or a specific reward.
    Repeated runs also read the reward list again before claiming rewards.
    """
    attempts = (
        settings.input_request_attempts if method.upper() == "GET" or retry_safe else 1
    )
    for attempt in range(1, attempts + 1):
        retry_after = 0.0
        try:
            response = requests.request(
                method,
                f"{settings.input_base_url.rstrip('/')}{path}",
                headers=HEADERS,
                impersonate="chrome124",
                timeout=(10, settings.input_request_timeout),
                **kwargs,
            )
        except (ConnectionError, Timeout) as exc:
            reason = type(exc).__name__
        except RequestException as exc:
            raise APIError(f"{path} 请求失败，{type(exc).__name__}") from None
        else:
            status = response.status_code
            if status in RETRYABLE_HTTP_CODES:
                reason = _http_error_reason(response)
                try:
                    retry_after = float(response.headers.get("Retry-After", "0"))
                except ValueError:
                    pass
            elif not 200 <= status < 300:
                raise APIError(f"{path} 请求失败，{_http_error_reason(response)}")
            else:
                try:
                    payload = response.json()
                except ValueError:
                    reason = "响应不是有效 JSON"
                else:
                    if not isinstance(payload, dict):
                        raise APIError(f"{path} 响应必须是 JSON 对象")
                    code = _business_code(payload, path)
                    if code in accepted_codes:
                        return payload
                    message = _safe_message(payload.get("msg", "未知错误"))
                    hint = ""
                    if code == 10105:
                        hint = "，请更新 COOKIE 并核对获取它时的 USER_AGENT"
                    raise APIError(f"{path} 业务错误 {code}，{message}{hint}")

        if attempt == attempts:
            raise APIError(f"{path} 在 {attempt} 次尝试后仍失败，{reason}")
        delay = min(
            max(settings.input_retry_delay * 2 ** (attempt - 1), retry_after),
            120,
        ) + random.uniform(0, 1)
        logging.warning(
            "%s 第 %s/%s 次请求失败（%s），%.1f 秒后重试",
            path,
            attempt,
            attempts,
            reason,
            delay,
        )
        time.sleep(delay)
    raise AssertionError("Request attempts must be positive")


def do_seal(type_: SealType):
    return _request_json(
        "POST",
        "/api/home/active/online2312/doSeal",
        data={"type": type_},
    )


def is_login_in():
    return _request_json(
        "GET",
        "/api/home/sysMsg/getSysMsg",
        params={"page": 1, "limit": 10, "tempsuid": str(uuid.uuid4())},
    )


def sign_in():
    result = _request_json(
        "POST",
        "/api/home/sign/signIn",
        accepted_codes=SIGN_IN_CODES,
        retry_safe=True,
        params={"tempsuid": str(uuid.uuid4())},
        data={"tempsuid": str(uuid.uuid4())},
    )
    logging.info(
        "签到请求完成，业务状态码 %s，%s",
        _safe_message(result["code"]),
        _safe_message(result.get("msg", "未提供消息")),
    )
    return result


def like():
    return _request_json(
        "POST",
        "/api/home/posts/like",
        params={"tempsuid": str(uuid.uuid4())},
        data={"id": settings.input_like_post_id, "type": 1},
    )


def comment():
    return _request_json(
        "POST",
        "/api/home/posts/comment",
        params={"tempsuid": str(uuid.uuid4())},
        data={
            "content": settings.input_comment_content,
            "posts_id": settings.input_comment_post_id,
            "parent_id": "0",
            "root_parent": "0",
            "comment_pic": "",
        },
    )


def get_user_info():
    return _request_json("GET", "/api/home/userInfo/getUserInfo", params={"page": 1})


def get_sign_reward(id_, month):
    return _request_json(
        "POST",
        "/api/home/sign/getSignReward",
        retry_safe=True,
        params={"tempsuid": str(uuid.uuid4())},
        data={"id": id_, "month": month, "tempsuid": str(uuid.uuid4())},
    )


def get_sign_reward_list(month):
    result = _request_json(
        "GET",
        "/api/home/sign/signRewardList",
        params={"month": month, "tempsuid": str(uuid.uuid4())},
    )
    try:
        return SignRewardListResponse.model_validate(result).data
    except ValidationError:
        raise APIError("签到奖励列表结构发生变化，请检查接口兼容性") from None
