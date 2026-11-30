"""红测丙 — 「释后锁额互斥」争用桩线双抢不得无锁双成。

争用失败测：钩稽桩线双抢「释后锁额互斥」，无锁双成即红。
败方禁伪装终局放行；争用痕单列 /api/audit/lock-amount-contention。
"""
from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import db as dbmod  # noqa: E402

DB = ROOT / "data" / "test_feat_lock_amt_race.db"
dbmod.DB_PATH = DB

from app import app  # noqa: E402
from race_feat_lock_amt_after_rel import run_race  # noqa: E402

RESOURCE_KEY = "释后锁额互斥"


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


def released_ctx(client, h, amount: str) -> dict:
    intent = client.post(
        "/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": _code("INT-RACE"),
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": amount,
            "depositor": "0xrace",
        },
    ).json()
    iid = intent["id"]
    client.post(f"/api/xchain/lock-intents/{iid}/lock", headers=h)
    wit = client.post(
        "/api/xchain/witnesses",
        headers=h,
        json={"witness_code": _code("WIT-RACE"), "intent_id": iid, "relayer_id": 1},
    ).json()
    client.post(f"/api/xchain/witnesses/{wit['id']}/seal", headers=h)
    mint = client.post(
        "/api/xchain/mint-vouchers/official",
        headers=h,
        json={
            "voucher_code": _code("MVT-RACE"),
            "intent_id": iid,
            "attestation_id": wit["id"],
            "dst_chain_id": 2,
        },
    ).json()
    chal = client.post(
        "/api/xchain/challenge-locks",
        headers=h,
        json={"lock_code": _code("CHL-RACE"), "intent_id": iid, "hours": 0},
    ).json()
    book = client.post(
        "/api/xchain/redeem-books/post",
        headers=h,
        json={
            "book_code": _code("RDM-RACE"),
            "intent_id": iid,
            "challenge_lock_id": chal["id"],
            "mint_voucher_id": mint["id"],
            "redeem_amount": amount,
        },
    ).json()
    rel = client.post(
        "/api/xchain/origin-releases/execute",
        headers=h,
        json={
            "release_code": _code("REL-RACE"),
            "intent_id": iid,
            "redeem_book_id": book["id"],
            "challenge_lock_id": chal["id"],
        },
    )
    assert rel.status_code == 200, rel.text
    return {"intent_id": iid, "intent_code": intent["intent_code"], "amount": amount}


def test_double_draft_race_has_single_winner(client):
    h = login(client)
    amount = "640000000000000000"
    ctx = released_ctx(client, h, amount)

    race = run_race(client, h, ctx["intent_id"], ["650000000000000000", "660000000000000000"])
    assert not any(race["errors"]), race["errors"]
    statuses = [r["status"] for r in race["results"] if r]

    # 释后双抢必须一成一败，禁无锁双成
    assert sorted(statuses) == [200, 409], f"释后锁额互斥失守：{statuses}"
    winner = next(r for r in race["results"] if r["status"] == 200)
    loser = next(r for r in race["results"] if r["status"] == 409)
    assert winner["body"]["status"] == "draft"
    # 败方禁伪装终局放行
    assert loser["body"]["status"] != "draft"
    assert "释后锁额互斥" in loser["body"]["detail"]

    # 双抢后正式锁额仍为原额，草案数恰为 1（胜方）
    with dbmod.connect() as conn:
        official = conn.execute(
            "SELECT amount_wei FROM lock_intents WHERE id=?", (ctx["intent_id"],)
        ).fetchone()["amount_wei"]
        drafts = conn.execute(
            "SELECT COUNT(*) c FROM amount_change_drafts WHERE intent_id=? AND status='draft'",
            (ctx["intent_id"],),
        ).fetchone()["c"]
    assert official == amount
    assert drafts == 1, "双抢不得落两份草案"

    # 争用痕单列
    ev = client.get("/api/audit/lock-amount-contention", headers=h)
    assert ev.status_code == 200, ev.text
    rows = [r for r in ev.json() if r["target"] == ctx["intent_code"]]
    assert rows, "释后锁额争用须单列争用痕"
    assert any(r["resource_key"] == RESOURCE_KEY and r["requester"] == "operator" for r in rows)


def test_contention_events_carry_resource_key(client):
    h = login(client)
    ev = client.get("/api/locks", headers=h).json()
    assert any(
        e["resource_key"] == RESOURCE_KEY and e["action"] == "release" for e in ev
    ), "胜方须释放「释后锁额互斥」并留痕"
    contended = [
        e for e in ev if e["resource_key"] == RESOURCE_KEY and "rejected-pending" in (e["reason"] or "")
    ]
    assert contended, "争用败方须在「释后锁额互斥」留拒写痕"
