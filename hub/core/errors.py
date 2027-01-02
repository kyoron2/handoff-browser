"""统一业务异常定义。

所有业务模块（accounts / browser / ai / system）统一抛出本文件中的异常，
由 FastAPI 异常处理中间件或 MCP Server 统一映射为对应的 HTTP 状态码或工具错误响应。
"""

from __future__ import annotations


class HubError(Exception):
    """Handoff 业务异常基类，携带建议的 HTTP 状态码与可选错误码。"""

    status_code: int = 400
    error_code: str = "hub_error"

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str | None = None,
        extra: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        if error_code is not None:
            self.error_code = error_code
        self.extra: dict = dict(extra) if isinstance(extra, dict) else {}


class ValidationError(HubError):
    """请求参数或业务规则校验失败（HTTP 400）。"""

    status_code = 400
    error_code = "validation_error"


class GuardrailBlockedError(HubError):
    """AI 操作被只读模式、暂停开关、域名白名单或租约护栏拦截（HTTP 403）。"""

    status_code = 403
    error_code = "guardrail_blocked"


class NotFoundError(HubError):
    """目标账号、代理预设、情景组或手册不存在（HTTP 404）。"""

    status_code = 404
    error_code = "not_found"


class ConflictError(HubError):
    """资源状态冲突（如租约占用、重名或并发修改，HTTP 409）。"""

    status_code = 409
    error_code = "conflict"


class PayloadTooLargeError(HubError):
    """请求体超出大小限制（HTTP 413）。"""

    status_code = 413
    error_code = "payload_too_large"


class ProxyUnreachableError(HubError):
    """配置的代理服务器不可达，拒绝降级直连以防串 IP（HTTP 502）。"""

    status_code = 502
    error_code = "proxy_unreachable"


class ServiceUnavailableError(HubError):
    """外部运行时或本地服务暂不可用（HTTP 503）。"""

    status_code = 503
    error_code = "service_unavailable"
