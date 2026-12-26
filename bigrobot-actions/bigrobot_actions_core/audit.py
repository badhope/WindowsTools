"""防篡改审计哈希链（移植自 BigRobot `core/store.py` 的 _audit_hash / AuditChain）。

每条记录保存 `payload` 的规范化 JSON 文本，哈希把前一条的 hash 串进来：
    hash = sha256(f"{prev}|{ts}|{actor}|{kind}|{payload_json}")
`verify()` 从创世（或裁剪后的锚点）重算整条链，任何一条被改动都会在断点暴露。

与 BigRobot 的差异：存储从 SQLite 换成插件 KV（JSON），因此带 `anchor` 与 `next_id`；
超过 `max_entries` 时丢最旧的一条并把它的 hash 记为新的锚点（验证仍能通过）。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Optional


def audit_hash(prev: str, ts: str, actor: str, kind: str, payload_json: str) -> str:
    material = f"{prev}|{ts}|{actor}|{kind}|{payload_json}".encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def canonical_payload(payload: Any) -> str:
    return json.dumps(payload if payload is not None else {}, ensure_ascii=False,
                      sort_keys=True, default=str)


class AuditChain:
    def __init__(self, max_entries: int = 2000, anchor: str = "", next_id: int = 1):
        self.max_entries = max(1, int(max_entries))
        self.anchor: str = anchor or ""
        self.next_id: int = int(next_id or 1)
        self.entries: list[dict] = []

    def __len__(self) -> int:
        return len(self.entries)

    def append(self, ts: str, actor: str, kind: str, payload: Any) -> dict:
        prev = self.entries[-1]["hash"] if self.entries else self.anchor
        body = canonical_payload(payload)
        entry = {
            "id": self.next_id,
            "ts": ts,
            "actor": actor,
            "kind": kind,
            "payload": body,
            "hash": audit_hash(prev, ts, actor, kind, body),
        }
        self.next_id += 1
        self.entries.append(entry)
        self.trim()
        return entry

    def trim(self) -> None:
        """按 max_entries 裁剪最旧记录，并把被裁掉的最后一条 hash 设为新锚点。"""
        while len(self.entries) > self.max_entries:
            removed = self.entries.pop(0)
            self.anchor = removed["hash"]

    def verify(self) -> dict:
        """返回 {ok, checked, broken_at, reason}；从 anchor 起逐条重算。"""
        prev = self.anchor
        for entry in self.entries:
            try:
                expect = audit_hash(prev, entry["ts"], entry["actor"], entry["kind"], entry["payload"])
            except (KeyError, TypeError):
                return {"ok": False, "checked": len(self.entries), "broken_at": entry.get("id"),
                        "reason": "记录字段缺失"}
            if expect != entry.get("hash"):
                return {"ok": False, "checked": len(self.entries), "broken_at": entry.get("id"),
                        "reason": "哈希不匹配（记录被改动或顺序错乱）"}
            prev = entry["hash"]
        return {"ok": True, "checked": len(self.entries), "broken_at": None, "reason": ""}

    def tail(self, n: int = 10) -> list[dict]:
        n = max(1, int(n))
        out = []
        for entry in self.entries[-n:]:
            try:
                payload = json.loads(entry["payload"])
            except Exception:
                payload = {}
            out.append({
                "id": entry["id"],
                "ts": entry["ts"],
                "actor": entry["actor"],
                "kind": entry["kind"],
                "payload": payload,
                "hash": entry["hash"][:12],
            })
        return out

    def count_kinds(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entry in self.entries:
            counts[entry.get("kind", "?")] = counts.get(entry.get("kind", "?"), 0) + 1
        return counts

    def export_state(self) -> dict:
        return {
            "max_entries": self.max_entries,
            "anchor": self.anchor,
            "next_id": self.next_id,
            "entries": list(self.entries),
        }

    @classmethod
    def from_state(cls, state: Optional[dict], max_entries: int = 2000) -> "AuditChain":
        if not isinstance(state, dict):
            return cls(max_entries=max_entries)
        try:
            next_id = int(state.get("next_id") or 1)
        except (TypeError, ValueError):
            next_id = 1
        chain = cls(
            max_entries=max_entries,
            anchor=str(state.get("anchor") or ""),
            next_id=next_id,
        )
        entries = state.get("entries")
        if isinstance(entries, list):
            cleaned = []
            for e in entries:
                if not isinstance(e, dict):
                    continue
                try:
                    cleaned.append({
                        "id": int(e["id"]),
                        "ts": str(e["ts"]),
                        "actor": str(e["actor"]),
                        "kind": str(e["kind"]),
                        "payload": str(e["payload"]),
                        "hash": str(e["hash"]),
                    })
                except (KeyError, TypeError, ValueError):
                    continue
            chain.entries = cleaned
            if cleaned:
                chain.next_id = max(chain.next_id, cleaned[-1]["id"] + 1)
        return chain