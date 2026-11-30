"""变更时间线 — 含释后锁额勾稽。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from auth import current_user
from db import connect, rows_to_list
from lock_amounts import amount_view

router = APIRouter(prefix="/api/history", tags=["history"])


@router.get("/timeline")
def timeline(user=Depends(current_user), limit: int = Query(100, le=500)):
    with connect() as conn:
        changes = rows_to_list(
            conn.execute(
                "SELECT * FROM change_history ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        )
        audits = rows_to_list(
            conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        )
        return {"changes": changes, "audits": audits}


@router.get("/entity/{entity_type}/{entity_id}")
def entity_history(entity_type: str, entity_id: int, user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT * FROM change_history WHERE entity_type=? AND entity_id=? ORDER BY id",
                (entity_type, entity_id),
            ).fetchall()
        )


@router.get("/lock-amount/{intent_id}")
def lock_amount_history(intent_id: int, user=Depends(current_user)):
    """释后锁额沿革：变更行 + 只读戳勾稽，须双写联查。"""
    with connect() as conn:
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
        if not intent:
            raise HTTPException(404, "意图不存在")
        changes = rows_to_list(
            conn.execute(
                "SELECT * FROM change_history WHERE entity_id=? AND entity_type IN "
                "('lock_intents','amount_change_drafts') ORDER BY id",
                (intent_id,),
            ).fetchall()
        )
        drafts = rows_to_list(
            conn.execute(
                "SELECT * FROM amount_change_drafts WHERE intent_id=? ORDER BY id", (intent_id,)
            ).fetchall()
        )
        view = amount_view(conn, intent_id)
        return {
            "intent_id": intent_id,
            "intent_code": intent["intent_code"],
            "changes": changes,
            "drafts": drafts,
            "seal": view["seal"],
            "official_amount_wei": view["official_amount_wei"],
            "crosscheck": view["crosscheck"],
        }
