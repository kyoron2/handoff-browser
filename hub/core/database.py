"""SQLAlchemy 2.x 数据库底座：管理 SQLite 连接、WAL 模式、Session 与幂等补列迁移。

100% 兼容既有 data/vault.db 表结构；PRAGMA journal_mode=WAL 仅在 init_db()
执行一次，避免每次读连接争抢写锁；提供 data_dir/profiles_dir 动态属性防多进程脑裂。
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from hub.core.config import get_db_path


class Base(DeclarativeBase):
    """全部业务模块 ORM 模型的统一基类。"""


# 老库兼容：启动时幂等检查并补齐历史增量列。
_MIGRATION_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("accounts", "pinned", "INTEGER NOT NULL DEFAULT 0"),
    ("accounts", "tags", "TEXT NOT NULL DEFAULT '[]'"),
    ("accounts", "ai_readonly", "INTEGER NOT NULL DEFAULT 0"),
    ("accounts", "ai_paused", "INTEGER NOT NULL DEFAULT 0"),
    ("accounts", "ai_allowed_domains", "TEXT NOT NULL DEFAULT ''"),
    ("accounts", "quick_urls", "TEXT NOT NULL DEFAULT '[]'"),
    ("accounts", "proxy_profile_id", "TEXT NOT NULL DEFAULT ''"),
    ("accounts", "last_opened_at", "REAL NOT NULL DEFAULT 0"),
    ("accounts", "open_count", "INTEGER NOT NULL DEFAULT 0"),
    ("ai_leases", "holder_pid", "INTEGER NOT NULL DEFAULT 0"),
)


def _configure_sqlite_engine(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _connection_record) -> None:  # type: ignore[no-untyped-def]
        cursor = dbapi_conn.cursor()
        # 仅设置轻量连接级 PRAGMA；journal_mode=WAL 只在 init_db() 设置一次。
        cursor.execute("PRAGMA busy_timeout=15000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _ensure_models_imported() -> None:
    """延迟导入全部业务模型以注册到 Base.metadata，避免循环导入。"""
    import hub.accounts.models  # noqa: F401
    import hub.ai.models  # noqa: F401
    import hub.system.models  # noqa: F401


def _run_migrations(engine: Engine) -> None:
    with engine.begin() as conn:
        # 仅在初始化时设置 WAL 模式，避免读连接每次争抢写锁。
        conn.execute(text("PRAGMA journal_mode=WAL"))
        table_cols: dict[str, set[str]] = {}
        for table, col_name, col_ddl in _MIGRATION_COLUMNS:
            if table not in table_cols:
                rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
                table_cols[table] = {row[1] for row in rows}
            if col_name not in table_cols[table]:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_ddl}"))
                table_cols[table].add(col_name)


class Database:
    """封装 SQLite Engine 与 sessionmaker，支持运行期热切换 vault.db 路径。"""

    def __init__(self, db_path: Path | None = None) -> None:
        self._lock = threading.RLock()
        self.db_path = (db_path if db_path is not None else get_db_path()).resolve()
        self.engine: Engine = self._build_engine(self.db_path)
        self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False, autoflush=False)
        self.init_db()

    @property
    def data_dir(self) -> Path:
        """动态返回当前 vault.db 所在的数据目录，避免按值缓存导致脑裂。"""
        return self.db_path.parent

    @property
    def profiles_dir(self) -> Path:
        """动态返回当前数据目录下的浏览器隔离配置目录。"""
        return self.db_path.parent / "profiles"

    def _build_engine(self, path: Path) -> Engine:
        path.parent.mkdir(parents=True, exist_ok=True)
        (path.parent / "profiles").mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            f"sqlite:///{path.as_posix()}",
            future=True,
            connect_args={"check_same_thread": False, "timeout": 15},
        )
        _configure_sqlite_engine(engine)
        return engine

    def init_db(self) -> None:
        """创建缺失的表与索引，并对老库执行幂等补列迁移。"""
        with self._lock:
            _ensure_models_imported()
            Base.metadata.create_all(self.engine)
            _run_migrations(self.engine)

    def switch_db_path(self, new_db_path: Path) -> None:
        """热切换到新的 vault.db 路径并重新初始化表结构。"""
        with self._lock:
            old_engine = self.engine
            self.db_path = new_db_path.resolve()
            self.engine = self._build_engine(self.db_path)
            self._session_factory = sessionmaker(bind=self.engine, expire_on_commit=False, autoflush=False)
            self.init_db()
            old_engine.dispose()

    @contextmanager
    def session(self) -> Iterator[Session]:
        """提供一个自动提交/回滚的同步 SQLAlchemy Session 上下文。"""
        with self._lock:
            sess = self._session_factory()
            try:
                yield sess
                sess.commit()
            except Exception:
                sess.rollback()
                raise
            finally:
                sess.close()

    def dispose(self) -> None:
        """释放底层连接池资源。"""
        with self._lock:
            self.engine.dispose()
