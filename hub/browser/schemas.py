"""浏览器模块 Pydantic Schema：启停参数、代理测速与纯净登录接力模型。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class LaunchWindowSchema(BaseModel):
    """启动独立窗口请求参数。"""

    model_config = ConfigDict(extra="ignore")

    mode: str = "normal"
    url: str | None = None
    enable_cdp: bool = False
    minimize: bool | None = None
    show: bool = False
    restart_for_cdp: bool = False
    allow_direct_fallback: bool = False


class CdpAttachSchema(BaseModel):
    """单账号 CDP 桥接请求参数。"""

    model_config = ConfigDict(extra="ignore")

    restart_for_cdp: bool = False
    url: str | None = None


class OfficialLoginStartSchema(BaseModel):
    """启动纯净无 CDP 官方登录窗口请求体。"""

    model_config = ConfigDict(extra="ignore")

    browser: str = ""
    proxy_url: str = ""
    proxy_profile_id: str = ""
    start_url: str = ""
    url: str = ""


class OfficialLoginFinishSchema(BaseModel):
    """保存纯净登录账号请求体。"""

    model_config = ConfigDict(extra="ignore")

    profile_id: str
    label: str = ""
    email: str = ""
    tier: str = ""
    browser: str = ""
    proxy_url: str = ""
    proxy_profile_id: str = ""
    app_url: str = ""
    color: str = ""
    notes: str = ""
    tags: list[str] | str = Field(default_factory=list)


class OfficialLoginCancelSchema(BaseModel):
    profile_id: str


class ProxyTestSchema(BaseModel):
    """代理连通性与出口 IP 检测请求体。"""

    model_config = ConfigDict(extra="ignore")

    proxy_url: str = ""
    account_id: str = ""
    proxy_profile_id: str = ""
    check_exit_ip: bool = False
    timeout: float = 5.0


class BatchAccountIdsSchema(BaseModel):
    """批量清缓存 / 登录健康巡检请求体。"""

    model_config = ConfigDict(extra="ignore")

    account_ids: list[str] = Field(default_factory=list)
    scope: str = ""


class BundleLaunchSchema(BaseModel):
    """按标签或情景组批量启停兼容请求体。"""

    model_config = ConfigDict(extra="ignore")

    tag: str = ""
    account_ids: list[str] = Field(default_factory=list)
    mode: str = "normal"
    enable_cdp: bool = False
