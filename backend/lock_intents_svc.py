"""原链锁定意图登记 — 含释后锁额闸。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from auth import current_user, require_roles
from db import audit, connect, row_to_dict, rows_to_list, record_change
from lock_amounts import (
    DraftRejected,
    amount_view,
    create_draft_atomic,
    get_seal,
    record_reject,
)
from policies import guard_write_path

router = APIRouter(prefix="/api/xchain/lock-intents", tags=["lock-intents"])


class IntentBody(BaseModel):
    intent_code: str = Field(min_length=2, max_length=40)
    bridge_id: int
    src_chain_id: int
    asset_symbol: str
    amount_wei: str
    depositor: str
    dst_recipient: str = ""
    note: str = ""


class AmountBody(BaseModel):
    amount_wei: str
    reason: str = ""


class AmountDraftBody(BaseModel):
    new_amount_wei: str
    reason: str = ""


class PromoteBody(BaseModel):
    reason: str = ""


@router.get("")
def list_intents(user=Depends(current_user)):
    with connect() as conn:
        rows = conn.execute(
            "SELECT li.*, b.title bridge_title, s.seal_code release_seal_code, "
            "CASE WHEN s.id IS NULL THEN 0 ELSE 1 END amount_readonly "
            "FROM lock_intents li "
            "JOIN bridges b ON b.id=li.bridge_id "
            "LEFT JOIN release_amount_seals s ON s.intent_id=li.id "
            "ORDER BY li.id DESC"
        ).fetchall()
        return rows_to_list(rows)


@router.post("")
def create_intent(body: IntentBody, user=Depends(require_roles("operator", "admin"))):
    with connect() as conn:
        if conn.execute("SELECT id FROM lock_intents WHERE intent_code=?", (body.intent_code,)).fetchone():
            raise HTTPException(409, "意图号重复")
        cur = conn.execute(
            "INSERT INTO lock_intents(intent_code,bridge_id,src_chain_id,asset_symbol,amount_wei,depositor,"
            "status,locked_at,dst_recipient,note) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                body.intent_code,
                body.bridge_id,
                body.src_chain_id,
                body.asset_symbol,
                body.amount_wei,
                body.depositor,
                "draft",
                None,
                body.dst_recipient,
                body.note,
            ),
        )
        conn.commit()
        return get_intent(cur.lastrowid, user)


@router.get("/{intent_id}")
def get_intent(intent_id: int, user=Depends(current_user)):
    with connect() as conn:
        row = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
        if not row:
            raise HTTPException(404, "意图不存在")
        return row_to_dict(row)


@router.get("/{intent_id}/amount-view")
def intent_amount_view(intent_id: int, user=Depends(current_user)):
    with connect() as conn:
        return amount_view(conn, intent_id)


@router.post("/{intent_id}/amount")
def write_official_amount(
    intent_id: int, body: AmountBody, user=Depends(require_roles("operator", "admin"))
):
    """正式锁额直改一律拒写：释后凭只读戳拒；释前导流审计影子草案（乙路径）。"""
    with connect() as conn:
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
        if not intent:
            raise HTTPException(404, "意图不存在")
        seal = get_seal(conn, intent_id)
        if seal is not None:
            record_reject(conn, user["username"], intent["intent_code"], seal, body.amount_wei, "official-write")
            audit(conn, user["username"], "intent.amount.write_blocked", intent["intent_code"], body.amount_wei)
            conn.commit()
            raise HTTPException(
                409,
                f"释放完成后禁止再改锁定金额：释后锁额只读戳 {seal['seal_code']} 已锁定 "
                f"{seal['sealed_amount_wei']} wei，正式锁额栏零改",
            )
        audit(conn, user["username"], "intent.amount.direct_blocked", intent["intent_code"], body.amount_wei)
        conn.commit()
    raise HTTPException(409, "锁定金额须经审计影子金额草案（乙路径），正式锁额直改拒写")


@router.post("/{intent_id}/amount-draft")
def create_amount_draft(
    intent_id: int, body: AmountDraftBody, user=Depends(require_roles("operator", "admin"))
):
    """改额意图只落审计影子金额草案，正式锁额零改；待审草案不得并落。"""
    try:
        return create_draft_atomic(intent_id, body.new_amount_wei, body.reason, user["username"])
    except DraftRejected as exc:
        # 败方固定负载：完整 status 字段 + 争用键，禁伪装终局放行
        return JSONResponse(status_code=exc.status, content={"status": "rejected", "detail": exc.detail})


@router.post("/{intent_id}/amount-draft/{draft_id}/promote")
def promote_amount_draft(
    intent_id: int,
    draft_id: int,
    body: PromoteBody,
    user=Depends(require_roles("admin")),
):
    """审计升正：释前可覆盖正式锁额；释后一律拒写。"""
    with connect() as conn:
        intent = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
        if not intent:
            raise HTTPException(404, "意图不存在")
        draft = conn.execute(
            "SELECT * FROM amount_change_drafts WHERE id=? AND intent_id=?", (draft_id, intent_id)
        ).fetchone()
        if not draft:
            raise HTTPException(404, "金额草案不存在")
        seal = get_seal(conn, intent_id)
        if seal is not None:
            record_reject(
                conn, user["username"], intent["intent_code"], seal, draft["new_amount_wei"], "promote"
            )
            audit(conn, user["username"], "lock_amount.promote_blocked", intent["intent_code"], draft["draft_code"])
            conn.commit()
            raise HTTPException(
                409,
                f"释放完成后禁止再改锁定金额：释后锁额只读戳 {seal['seal_code']} 已锁定 "
                f"{seal['sealed_amount_wei']} wei，草案不得升正",
            )
        if draft["status"] != "draft":
            raise HTTPException(409, f"草案状态 {draft['status']} 不可升正")
        if draft["old_amount_wei"] != intent["amount_wei"]:
            raise HTTPException(409, "正式锁额已变动，草案基线失效，请重开草案")

        conn.execute(
            "UPDATE lock_intents SET amount_wei=? WHERE id=?", (draft["new_amount_wei"], intent_id)
        )
        conn.execute(
            "UPDATE amount_change_drafts SET status='promoted', promoted_at=?, promoted_by=? WHERE id=?",
            (time.time(), user["username"], draft_id),
        )
        record_change(
            conn,
            "lock_intents",
            intent_id,
            "amount_wei",
            draft["old_amount_wei"],
            draft["new_amount_wei"],
            user["username"],
        )
        audit(
            conn,
            user["username"],
            "lock_amount.promote",
            intent["intent_code"],
            f"{draft['old_amount_wei']}->{draft['new_amount_wei']} draft={draft['draft_code']}",
        )
        conn.commit()
        return amount_view(conn, intent_id)


@router.post("/{intent_id}/lock")
def lock_on_origin(intent_id: int, user=Depends(require_roles("operator", "admin"))):
    with connect() as conn:
        guard_write_path(conn, f"intent:{intent_id}", user["username"])
        row = conn.execute("SELECT * FROM lock_intents WHERE id=?", (intent_id,)).fetchone()
        if not row:
            raise HTTPException(404, "意图不存在")
        if row["status"] != "draft":
            raise HTTPException(409, "仅草案可锁定原链")
        conn.execute(
            "UPDATE lock_intents SET status='locked', locked_at=? WHERE id=?",
            (time.time(), intent_id),
        )
        record_change(conn, "lock_intents", intent_id, "status", "draft", "locked", user["username"])
        audit(conn, user["username"], "intent.lock", row["intent_code"], row["amount_wei"])
        conn.commit()
        return get_intent(intent_id, user)
