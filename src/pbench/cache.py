"""本地精确缓存（v2 §5.4 评委缓存 + §7.1 生成缓存规则）。

缓存键按项目1 的口径：``sha256(canonical_json({scope, 请求内容}))``，
``metadata`` 不参与键。键里带 ``scope``：

- ``"gen"``   生成缓存（仅 ``temperature == 0`` 时启用，§7.1）；
- ``"judge"`` 评委缓存（§5.4：评委 group + prompt hash + 渲染后 criteria +
  input/reference 规范化 JSON + 被评输出）。

SQLite 存响应与 TTL；命中/未命中计数供看板与测试断言。
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
  key TEXT PRIMARY KEY,
  scope TEXT NOT NULL,
  response_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  hit_count INTEGER NOT NULL DEFAULT 0
);
"""


class CacheKey:
    """缓存键：``sha256(canonical_json({scope, ...payload}))``；``metadata`` 不参与。"""

    __slots__ = ("scope", "payload")

    def __init__(self, scope: str, payload: dict[str, Any]) -> None:
        self.scope = scope
        self.payload = payload

    def render(self) -> str:
        blob = json.dumps(
            {"scope": self.scope, **self.payload},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return blob

    def hex(self) -> str:
        import hashlib

        return hashlib.sha256(self.render().encode("utf-8")).hexdigest()

    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, CacheKey):
            return NotImplemented
        return self.hex() == other.hex()

    def __hash__(self) -> int:
        return hash(self.hex())


class LocalCache:
    """SQLite 精确缓存；``now_fn`` 可注入以便测试 TTL。"""

    def __init__(
        self, db_path: str | Path | None = None, ttl_s: int = 604_800, now_fn: Any = None
    ) -> None:
        self.ttl_s = ttl_s
        self._now = now_fn or time.time
        if db_path is None:
            import tempfile

            db_path = Path(tempfile.gettempdir()) / f"pbench_cache_{id(self)}.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.hits = 0
        self.misses = 0
        conn = self._connect()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, key: CacheKey) -> Any | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT response_json, hit_count, expires_at FROM cache WHERE key = ?",
                (key.hex(),),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            self.misses += 1
            return None
        if self._now() > float(row["expires_at"]):
            self._delete(key.hex())
            self.misses += 1
            return None
        conn = self._connect()
        try:
            conn.execute(
                "UPDATE cache SET hit_count = hit_count + 1 WHERE key = ?", (key.hex(),)
            )
            conn.commit()
        finally:
            conn.close()
        self.hits += 1
        return json.loads(row["response_json"])

    def put(self, key: CacheKey, response: Any) -> None:
        now_iso = datetime.now(UTC).isoformat()
        expires = self._now() + self.ttl_s
        payload = json.dumps(response, ensure_ascii=False, default=str)
        conn = self._connect()
        try:
            sql = (
                "INSERT OR REPLACE INTO cache "
                "(key, scope, response_json, created_at, expires_at, hit_count) "
                "VALUES (?, ?, ?, ?, ?, 0)"
            )
            conn.execute(sql, (key.hex(), key.scope, payload, now_iso, expires))
            conn.commit()
        finally:
            conn.close()

    def _delete(self, key_hex: str) -> None:
        conn = self._connect()
        try:
            conn.execute("DELETE FROM cache WHERE key = ?", (key_hex,))
            conn.commit()
        finally:
            conn.close()

    def stats(self) -> dict[str, int]:
        conn = self._connect()
        try:
            row = conn.execute("SELECT COUNT(*) AS n FROM cache").fetchone()
        finally:
            conn.close()
        return {"entries": int(row["n"]), "hits": self.hits, "misses": self.misses}
