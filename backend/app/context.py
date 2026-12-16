from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class TenantCtx:
    """Everything the agent is allowed to know about one database/session."""

    mode: str = "demo"  # demo | schema_only | connected
    dialect: str = "postgres"
    allowed_tables: set[str] = field(default_factory=set)
    schema_ctx: str = ""
    sensitive_cols: set[str] = field(default_factory=set)
    tenant_id: str = "demo"
    max_rows: int = 1000
    statement_timeout_ms: int = 5000
    # Connected mode only. Never log or store this value.
    read_uri: str | None = None
    schema: dict[str, Any] = field(default_factory=dict)
    include_samples: bool = True
    glossary: str = ""

    @property
    def is_byod(self) -> bool:
        return self.mode in ("schema_only", "connected")

    def allowed_table_match(self, db: str | None, name: str) -> bool:
        name = name.lower()
        full = f"{(db or '').lower()}.{name}" if db else name
        if full in self.allowed_tables or name in self.allowed_tables:
            return True
        # An unqualified table resolves through the search_path; allow it when
        # any allowed schema has that table and no conflicting schema is given.
        if not db:
            return any(a.split(".")[-1] == name for a in self.allowed_tables)
        return False

    def sensitive_names(self) -> set[str]:
        return {c.split(".")[-1].lower() for c in self.sensitive_cols}
