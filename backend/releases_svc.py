"""原链释放令 — 须赎回册与挑战满期；释放完结同事务落释后锁额只读戳。"""
from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from lock_amounts import REJECT_PREFIX, get_seal
from policies import challenge_period_cleared, require_redeem_posted

router = APIRouter(prefix="/api/xchain/origin-releases", tags=["origin-releases"])


class ReleaseBody(BaseModel):
    release_code: str = Field(min_length=2, max_length=40)
    intent_id: int
    redeem_book_id: int
    challenge_lock_id: int
    tx_ref: str = ""
    note: str = ""


@router.get("")
def list_releases(user=Depends(current_user)):
    with connect() as conn:
        return rows_to_list(
            conn.execute(
                "SELECT ro.*, s.seal_code release_seal_code, s.sealed_amount_wei "
                "FROM release_orders ro "
                "LEFT JOIN release_amount_seals s ON s.intent_id=ro.intent_id "
                "ORDER BY ro.id DESC"
            ).fetchall()
        )


@router.post("/execute")
def execute_release(body: ReleaseBody, user=Depends(require_roles("operator", "admin"))):
    with connect() as conn:
        require_redeem_posted(conn, body.intent_id)
        chal = conn.execute("SELECT * FROM challenge_locks WHERE id=?", (body.challenge_lock_id,)).fetchone()
        if not chal or chal["intent_id"] != body.intent_id:
            raise HTTPException(409, "挑战锁不匹配")
        if not challenge_period_cleared(conn, body.challenge_lock_id):
            raise HTTPException(409, "挑战期未满不可释放原链资产")
        book = conn.execute(
            "SELECT * FROM redeem_books WHERE id=? AND status='posted'", (body.redeem_book_id,)
        ).fetchone()
        if not book or book["intent_id"] != body.intent_id:
            raise HTTPException(409, "赎回册无效")
        if conn.execute("SELECT id FROM release_orders WHERE release_code=?", (body.release_code,)).fetchone():
            raise HTTPException(409, "释放号重复")
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (body.intent_id,)).fetchone()
        if not intent:
            raise HTTPException(404, "意图不存在")
        if get_seal(conn, body.intent_id) is not None:
            raise HTTPException(409, "该意图已释放，释后锁额只读戳已落，不可重复释放")
        cur = conn.execute(
            "INSERT INTO release_orders(release_code,intent_id,redeem_book_id,status,released_at,released_by,tx_ref,note)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (
                body.release_code,
                body.intent_id,
                body.redeem_book_id,
                "released",
                time.time(),
                user["username"],
                body.tx_ref,
                body.note,
            ),
        )
        release_id = cur.lastrowid
        # 释后锁额只读戳与释放完结同事务勾稽
        seal_code = f"SEAL-{int(time.time() * 1000) % 10_000_000:07d}-{uuid.uuid4().hex[:4]}"
        conn.execute(
            "INSERT INTO release_amount_seals(seal_code,intent_id,release_order_id,sealed_amount_wei,"
            "read_only,created_at,actor) VALUES(?,?,?,?,?,?,?)",
            (
                seal_code,
                body.intent_id,
                release_id,
                intent["amount_wei"],
                1,
                time.time(),
                user["username"],
            ),
        )
        conn.execute("UPDATE lock_intents SET status='released' WHERE id=?", (body.intent_id,))
        audit(conn, user["username"], "release.execute", body.release_code, f"tx={body.tx_ref} seal={seal_code}")
        record_change(conn, "release_orders", release_id, "status", "pending", "released", user["username"])
        record_change(
            conn, "lock_intents", body.intent_id, "amount_seal", "", f"{REJECT_PREFIX} / {seal_code}", user["username"]
        )
        conn.commit()
        return row_to_dict(conn.execute("SELECT * FROM release_orders WHERE id=?", (release_id,)).fetchone())
