"""系统模块 ORM 表定义，精确映射既有 vault.db 的 settings 键值表。"""

from __future__ import annotations

from sqlalchemy import Text
from sqlalchemy.orm import Mapped, mapped_column

from hub.core.database import Base


class Setting(Base):
    """全局键值配置表。"""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
