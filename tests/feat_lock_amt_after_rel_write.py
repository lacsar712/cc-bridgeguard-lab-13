"""红测甲 — 释放完成后仍改写锁定金额正式栏，必须整笔拒写。

复现起笔：释放完成后锁定金额仍可被改写。
失败测甲盯「释后仍改写锁定金额正式栏」：正式锁额区零改。
"""
from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

DB = ROOT / "data" / "test_feat_lock_amt_write.db"
dbmod.DB_PATH = DB

from app import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    if DB.exists():
        DB.unlink()
    dbmod.DB_PATH = DB
    dbmod.init_db()
    with TestClient(app) as c:
        yield c


def login(client, username="operator", password="mint123"):
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _code(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def prepare_chain(client, h, amount: str, *, draft_amount: str | None = None):
    """建好完整铸赎链，停在释放前；可先落审计影子金额草案。"""
    intent = client.post(
        "/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": _code("INT-LK"),
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": amount,
            "depositor": "0xfeat",
            "dst_recipient": "0xfeatdst",
            "note": "释后锁额红测",
        },
    )
    assert intent.status_code == 200, intent.text
    iid = intent.json()["id"]
    assert client.post(f"/api/xchain/lock-intents/{iid}/lock", headers=h).status_code == 200

    wit = client.post(
        "/api/xchain/witnesses",
        headers=h,
        json={"witness_code": _code("WIT-LK"), "intent_id": iid, "relayer_id": 1, "proof_digest": "0xfeat"},
    )
    assert wit.status_code == 200, wit.text
    wid = wit.json()["id"]
    assert client.post(f"/api/xchain/witnesses/{wid}/seal", headers=h).status_code == 200

    mint = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": _code("MVT-LK"),
            "intent_id": iid,
            "attestation_id": wid,
            "dst_chain_id": 2,
            "minted_amount": amount,
        },
    )
    assert mint.status_code == 200, mint.text
    vid = mint.json()["id"]

    chal = client.post(
        "/api/xchain/challenge-locks",
        headers=h,
        json={"lock_code": _code("CHL-LK"), "intent_id": iid, "hours": 0},
    )
    assert chal.status_code == 200, chal.text
    cid = chal.json()["id"]

    book = client.post(
        "/api/xchain/redeem-books/post",
        headers=h,
        json={
            "book_code": _code("RDM-LK"),
            "intent_id": iid,
            "challenge_lock_id": cid,
            "mint_voucher_id": vid,
            "redeem_amount": amount,
        },
    )
    assert book.status_code == 200, book.text
    bid = book.json()["id"]

    draft_id = None
    if draft_amount is not None:
        draft = client.post(
            f"/api/xchain/lock-intents/{iid}/amount-draft",
            headers=h,
            json={"new_amount_wei": draft_amount, "reason": "释放前审计草案"},
        )
        assert draft.status_code == 200, draft.text
        draft_id = draft.json()["id"]
        # 草案只落审计影子金额，正式锁额零改
        rows = client.get("/api/xchain/lock-intents", headers=h).json()
        assert _row(rows, iid)["amount_wei"] == amount

    return {
        "intent_id": iid,
        "intent_code": intent.json()["intent_code"],
        "challenge_id": cid,
        "book_id": bid,
        "amount": amount,
        "draft_id": draft_id,
        "draft_amount": draft_amount,
    }


def release(client, h, ctx):
    rel = client.post(
        "/api/xchain/origin-releases/execute",
        headers=h,
        json={
            "release_code": _code("REL-LK"),
            "intent_id": ctx["intent_id"],
            "redeem_book_id": ctx["book_id"],
            "challenge_lock_id": ctx["challenge_id"],
            "tx_ref": "0xreleasefeat",
        },
    )
    assert rel.status_code == 200, rel.text
    return rel.json()


def _row(rows, intent_id):
    for r in rows:
        if r["id"] == intent_id:
            return r
    raise AssertionError(f"intent {intent_id} not found")


def test_release_writes_readonly_seal_in_same_txn(client):
    h = login(client)
    amount = "880000000000000000"
    ctx = prepare_chain(client, h, amount)
    rel = release(client, h, ctx)

    with dbmod.connect() as conn:
        seal = conn.execute(
            "SELECT * FROM release_amount_seals WHERE intent_id=?", (ctx["intent_id"],)
        ).fetchone()
        assert seal is not None, "释放完结必须同事务落释后锁额只读戳"
        assert seal["release_order_id"] == rel["id"]
        assert seal["sealed_amount_wei"] == amount
        assert int(seal["read_only"]) == 1
        official = conn.execute(
            "SELECT amount_wei FROM lock_intents WHERE id=?", (ctx["intent_id"],)
        ).fetchone()["amount_wei"]
        assert official == amount

    view = client.get(f"/api/xchain/lock-intents/{ctx['intent_id']}/amount-view", headers=h)
    assert view.status_code == 200, view.text
    body = view.json()
    assert body["readonly_stamp"] == "释后锁额只读戳"
    assert body["seal"]["sealed_amount_wei"] == amount
    assert body["official_amount_wei"] == amount
    assert body["crosscheck"]["ok"] is True


def test_after_release_official_amount_write_is_rejected(client):
    h = login(client)
    amount = "910000000000000000"
    ctx = prepare_chain(client, h, amount)
    release(client, h, ctx)

    r = client.post(
        f"/api/xchain/lock-intents/{ctx['intent_id']}/amount",
        headers=h,
        json={"amount_wei": "1", "reason": "释后试改正式栏"},
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "释放完成后禁止再改锁定金额" in detail
    assert "释后锁额只读戳" in detail

    # 正式锁额区零改
    rows = client.get("/api/xchain/lock-intents", headers=h).json()
    assert _row(rows, ctx["intent_id"])["amount_wei"] == amount
    with dbmod.connect() as conn:
        official = conn.execute(
            "SELECT amount_wei FROM lock_intents WHERE id=?", (ctx["intent_id"],)
        ).fetchone()["amount_wei"]
        assert official == amount

    # 拒写须留释后只读戳与锁额对照
    logs = client.get("/api/audit/lock-amounts", headers=h)
    assert logs.status_code == 200, logs.text
    view = client.get(f"/api/xchain/lock-intents/{ctx['intent_id']}/amount-view", headers=h).json()
    seal_code = view["seal"]["seal_code"]
    matched = [
        a
        for a in logs.json()
        if a["action"] == "lock_amount.reject"
        and a["target"] == ctx["intent_code"]
        and seal_code in a["detail"]
        and amount in a["detail"]
    ]
    assert matched, "拒写必须留只读戳与锁额对照"

    hist = client.get(f"/api/history/lock-amount/{ctx['intent_id']}", headers=h)
    assert hist.status_code == 200, hist.text
    hist_body = hist.json()
    assert hist_body["crosscheck"]["ok"] is True
    assert not any(
        c["field_name"] == "amount_wei" and c["new_value"] == "1"
        for c in hist_body["changes"]
    )


def test_draft_promote_after_release_is_rejected(client):
    """失败测甲：释放前落草案、释放后升正，正式锁额仍须零改。"""
    h = login(client)
    admin = login(client, "admin", "bridge123")
    amount = "920000000000000000"
    shadow = "930000000000000000"
    ctx = prepare_chain(client, h, amount, draft_amount=shadow)
    release(client, h, ctx)

    r = client.post(
        f"/api/xchain/lock-intents/{ctx['intent_id']}/amount-draft/{ctx['draft_id']}/promote",
        headers=admin,
        json={"reason": "释后升正"},
    )
    assert r.status_code == 409, r.text
    assert "释放完成后禁止再改锁定金额" in r.json()["detail"]

    with dbmod.connect() as conn:
        official = conn.execute(
            "SELECT amount_wei FROM lock_intents WHERE id=?", (ctx["intent_id"],)
        ).fetchone()["amount_wei"]
        assert official == amount
        draft = conn.execute(
            "SELECT * FROM amount_change_drafts WHERE id=?", (ctx["draft_id"],)
        ).fetchone()
        assert draft["status"] != "promoted"

    hist = client.get(f"/api/history/lock-amount/{ctx['intent_id']}", headers=h).json()
    assert not any(
        c["field_name"] == "amount_wei" and c["new_value"] == shadow for c in hist["changes"]
    )
