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


class HitlRuleSaveSchema(BaseModel):
    """创建或更新高危动作 HITL 审批规则请求体。"""

    model_config = ConfigDict(extra="ignore")

    id: str = ""
    name: str
    account_id: str = ""
    domain_pattern: str = ""
    action_type: str = "click_keyword"
    match_pattern: str = ""
    enabled: bool = True
    timeout_sec: int = 60


class HitlApprovalCreateSchema(BaseModel):
    """触发或模拟一条 HITL 待审批请求（用于测试或外部集成）。"""

    model_config = ConfigDict(extra="ignore")

    account_id: str = ""
    tool_name: str
    args: dict = Field(default_factory=dict)
    current_url: str = ""
    rule_id: str = ""


class HitlDecisionSchema(BaseModel):
    """人工对高危待审批动作做出裁决（approve / reject / readonly）。"""

    model_config = ConfigDict(extra="ignore")

    decision: str
    note: str = ""
