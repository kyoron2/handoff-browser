"""AI 模块 Pydantic Schema：护栏规则、审计筛选与 Playbook 契约。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class AIGuardUpdateSchema(BaseModel):
    """单窗口 AI 护栏更新请求体。"""

    model_config = ConfigDict(extra="ignore")

    ai_readonly: bool | None = None
    ai_paused: bool | None = None
    ai_allowed_domains: list[str] | str | None = None


class PlaybookSaveSchema(BaseModel):
    """创建或更新 Playbook 操作手册请求体。"""

    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    content: str = ""
    site: str = "general"
    slug: str = ""
    scope: str = "account"
    account_id: str = ""
    account_ids: list[str] = Field(default_factory=list)
    status: str = "draft"
    source: str = "user"
    template_id: str = ""


class PlaybookPatchSchema(BaseModel):
    """部分更新 Playbook 请求体。"""

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    description: str | None = None
    content: str | None = None
    scope: str | None = None
    status: str | None = None
    account_id: str | None = None
    account_ids: list[str] | None = None
