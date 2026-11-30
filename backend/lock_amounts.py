"""释后锁额闸 — 释放完成后禁止再改锁定金额。

主链路：释放完结时同事务落「释后锁额只读戳」；此后正式锁定金额栏整笔拒写。
改额意图只许落审计影子金额草案（乙路径），草案与正式锁额分写口，升正须审计审核；
释后升正一律拒写。滑杆改数、只读戳可编辑均属越线。

并发占位键：释后锁额互斥。草案落库整段以 SQLite ``BEGIN IMMEDIATE`` 串行，
败方不得伪装终局放行，争用痕单列到审计 ``lock_amount.contention``。
"""
from __future__ import annotations

import json
import sqlite3
import time
import uuid

from fastapi import HTTPException

import db as dbmod
from db import audit

RELEASE_LOCK_RESOURCE = "释后锁额互斥"
READONLY_STAMP = "释后锁额只读戳"
REJECT_PREFIX = "释放完成后禁止再改锁定金额"


def get_seal(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM release_amount_seals WHERE intent_id=?", (intent_id,)
    ).fetchone()


def active_draft(conn: sqlite3.Connection, intent_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM amount_change_drafts WHERE intent_id=? AND status='draft' "
        "ORDER BY id DESC LIMIT 1",
        (intent_id,),
    ).fetchone()


def _seal_payload(seal: sqlite3.Row | None) -> dict | None:
    if seal is None:
        return None
    return {
        "seal_code": seal["seal_code"],
        "sealed_amount_wei": seal["sealed_amount_wei"],
        "release_order_id": seal["release_order_id"],
        "read_only": bool(seal["read_only"]),
        "created_at": seal["created_at"],
        "actor": seal["actor"],
    }


def _draft_payload(draft: sqlite3.Row | None) -> dict | None:
    if draft is None:
        return None
    return {
        "id": draft["id"],
        "draft_code": draft["draft_code"],
        "old_amount_wei": draft["old_amount_wei"],
        "new_amount_wei": draft["new_amount_wei"],
        "status": draft["status"],
        "reason": draft["reason"],
        "created_by": draft["created_by"],
        "created_at": draft["created_at"],
    }


def crosscheck(seal: sqlite3.Row | None, official_amount: str) -> dict:
    """释后锁额只读戳须与正式锁额逐字勾稽。"""
    if seal is None:
        return {
            "ok": True,
            "has_seal": False,
            "read_only": False,
            "official_matches_seal": True,
        }
    return {
        "ok": int(seal["read_only"]) == 1 and seal["sealed_amount_wei"] == official_amount,
        "has_seal": True,
        "read_only": int(seal["read_only"]) == 1,
        "official_matches_seal": seal["sealed_amount_wei"] == official_amount,
    }


def amount_view(conn: sqlite3.Connection, intent_id: int) -> dict:
    intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
    if not intent:
        raise HTTPException(404, "锁定意图不存在")
    seal = get_seal(conn, intent_id)
    draft = active_draft(conn, intent_id)
    return {
        "intent_id": intent_id,
        "intent_code": intent["intent_code"],
        "status": intent["status"],
        "official_amount_wei": intent["amount_wei"],
        "editable": seal is None,
        "readonly_stamp": READONLY_STAMP if seal else "",
        "seal": _seal_payload(seal),
        "pending_draft": _draft_payload(draft),
        "crosscheck": crosscheck(seal, intent["amount_wei"]),
    }


def record_reject(
    conn: sqlite3.Connection,
    actor: str,
    intent_code: str,
    seal: sqlite3.Row,
    requested: str,
    channel: str,
) -> None:
    """拒写须留释后只读戳与锁额对照。"""
    audit(
        conn,
        actor,
        "lock_amount.reject",
        intent_code,
        f"{REJECT_PREFIX}：{READONLY_STAMP} {seal['seal_code']} 锁定 "
        f"{seal['sealed_amount_wei']} wei，请求 {requested} wei 被拒 · 通道={channel}",
    )


def _emit_lock_event(conn: sqlite3.Connection, holder: str, action: str, reason: str) -> None:
    prefix = "LK" if action == "acquire" else "LKR"
    code = f"{prefix}-{int(time.time() * 1000) % 10_000_000:07d}-{uuid.uuid4().hex[:4]}"
    conn.execute(
        "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
        "VALUES(?,?,?,?,?,?)",
        (code, RELEASE_LOCK_RESOURCE, holder, action, reason, time.time()),
    )


def _emit_contention(actor: str, intent_code: str, holder: str, outcome: str) -> None:
    """争用痕单列：独立连接落审计 + 互斥键拒写痕，勿随主事务回滚丢失。"""
    detail = json.dumps(
        {
            "resource_key": RELEASE_LOCK_RESOURCE,
            "holder": holder,
            "requester": actor,
            "outcome": outcome,
        },
        ensure_ascii=False,
    )
    with dbmod.connect() as conn:
        audit(conn, actor, "lock_amount.contention", intent_code, detail)
        code = f"LKC-{int(time.time() * 1000) % 10_000_000:07d}-{uuid.uuid4().hex[:4]}"
        conn.execute(
            "INSERT INTO lock_events(code,resource_key,holder,action,reason,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (
                code,
                RELEASE_LOCK_RESOURCE,
                actor,
                "contend",
                f"rejected-pending-draft intent={intent_code} holder={holder} outcome={outcome}",
                time.time(),
            ),
        )
        conn.commit()


class DraftRejected(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def create_draft_atomic(
    intent_id: int, new_amount_wei: str, reason: str, actor: str
) -> dict:
    """「释后锁额互斥」临界区：同一意图同时只许一笔待审草案落库。

    整段 BEGIN IMMEDIATE 串行；已存待审草案即判争用，败方拒写并单列争用痕。
    释后亦只落草案，正式锁额零改。
    """
    conn = sqlite3.connect(dbmod.DB_PATH, timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
        if intent is None:
            conn.execute("ROLLBACK")
            raise DraftRejected(404, "锁定意图不存在")

        pending = active_draft(conn, intent_id)
        if pending is not None:
            conn.execute("ROLLBACK")
            _emit_contention(actor, intent["intent_code"], pending["created_by"], "rejected-pending-draft")
            raise DraftRejected(
                409,
                f"{RELEASE_LOCK_RESOURCE}：待审草案 {pending['draft_code']} 占用中，争夺方不得再落草案",
            )

        seal = get_seal(conn, intent_id)
        code = f"AMD-{int(time.time() * 1000) % 10_000_000:07d}-{uuid.uuid4().hex[:4]}"
        _emit_lock_event(conn, actor, "acquire", f"{RELEASE_LOCK_RESOURCE} intent={intent['intent_code']}")
        cur = conn.execute(
            "INSERT INTO amount_change_drafts(draft_code,intent_id,old_amount_wei,new_amount_wei,status,"
            "reason,created_by,created_at,promoted_at,promoted_by,release_seal_code)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                code,
                intent_id,
                intent["amount_wei"],
                new_amount_wei,
                "draft",
                reason,
                actor,
                time.time(),
                None,
                None,
                seal["seal_code"] if seal else "",
            ),
        )
        audit(
            conn,
            actor,
            "lock_amount.draft",
            intent["intent_code"],
            f"{intent['amount_wei']}->{new_amount_wei} draft={code}",
        )
        _emit_lock_event(conn, actor, "release", f"{RELEASE_LOCK_RESOURCE} intent={intent['intent_code']}")
        conn.execute("COMMIT")
        return dict(conn.execute("SELECT * FROM amount_change_drafts WHERE id=?", (cur.lastrowid,)).fetchone())
    except DraftRejected:
        raise
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()
