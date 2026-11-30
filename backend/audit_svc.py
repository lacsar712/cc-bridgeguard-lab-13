"""审计日志只读 — 含锁额拒写与争用痕单列。"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query

from auth import current_user
from db import connect, rows_to_list

router = APIRouter(prefix="/api/audit", tags=["audit"])

LOCK_AMOUNT_ACTIONS = ("lock_amount.reject", "lock_amount.promote_blocked", "intent.amount.write_blocked")
CONTENTION_ACTIONS = ("lock_amount.contention",)


@router.get("")
def list_audit(
    user=Depends(current_user),
    action: str | None = Query(None),
    limit: int = Query(200, le=500),
):
    with connect() as conn:
        q = "SELECT * FROM audit_logs WHERE 1=1"
        args: list = []
        if action:
            q += " AND action LIKE ?"
            args.append(f"%{action}%")
        q += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        return rows_to_list(conn.execute(q, args).fetchall())


@router.get("/lock-amount-contention")
def lock_amount_contention(user=Depends(current_user), limit: int = Query(200, le=500)):
    """争用痕单列：释后锁额互斥的败方拒写痕（结构化字段）。"""
    with connect() as conn:
        marks = ",".join("?" * len(CONTENTION_ACTIONS))
        rows = rows_to_list(
            conn.execute(
                f"SELECT * FROM audit_logs WHERE action IN ({marks}) ORDER BY id DESC LIMIT ?",
                (*CONTENTION_ACTIONS, limit),
            ).fetchall()
        )
    out = []
    for row in rows:
        try:
            parsed = json.loads(row["detail"])
        except (TypeError, json.JSONDecodeError):
            parsed = {}
        out.append(
            {
                **row,
                "resource_key": parsed.get("resource_key", ""),
                "holder": parsed.get("holder", ""),
                "requester": parsed.get("requester", ""),
                "outcome": parsed.get("outcome", ""),
            }
        )
    return out


@router.get("/lock-amounts")
def lock_amount_audits(user=Depends(current_user), limit: int = Query(200, le=500)):
    """释后锁额拒写与升正阻断痕（只读戳与锁额对照）。"""
    with connect() as conn:
        marks = ",".join("?" * len(LOCK_AMOUNT_ACTIONS))
        return rows_to_list(
            conn.execute(
                f"SELECT * FROM audit_logs WHERE action IN ({marks}) ORDER BY id DESC LIMIT ?",
                (*LOCK_AMOUNT_ACTIONS, limit),
            ).fetchall()
        )
