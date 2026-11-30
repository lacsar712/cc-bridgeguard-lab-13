"""红测乙 — 锁定意图页不得把释后改额映成齐套假绿。

失败测乙盯「锁定意图页把释后改额映成齐套假绿」：
释后金额栏必须是只读戳，不是可编辑控件；改额入口关闭，影子草案分写口。

本红测直接读前端模板源码断言渲染契约（TestClient 不跑浏览器，但页面契约可静态核）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PYTHONPATH", str(ROOT / "backend"))

import db as dbmod  # noqa: E402

DB = ROOT / "data" / "test_feat_lock_amt_mirage.db"
dbmod.DB_PATH = DB

from app import app  # noqa: E402

FRONTEND = ROOT / "frontend"
INTENTS_VIEW = FRONTEND / "js" / "views" / "intents_view.js"
RELEASES_VIEW = FRONTEND / "js" / "views" / "releases_view.js"
API_JS = FRONTEND / "js" / "api.js"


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


def test_api_exposes_amount_view_and_draft(client):
    h = login(client)
    # 释放前：金额栏可改（尚未释放），草案与正式分写口
    intent = client.post(
        "/api/xchain/lock-intents",
        headers=h,
        json={
            "intent_code": "INT-MIRAGE-1",
            "bridge_id": 1,
            "src_chain_id": 1,
            "asset_symbol": "WETH",
            "amount_wei": "700000000000000000",
            "depositor": "0xmirage",
        },
    ).json()
    client.post(f"/api/xchain/lock-intents/{intent['id']}/lock", headers=h)

    view = client.get(f"/api/xchain/lock-intents/{intent['id']}/amount-view", headers=h)
    assert view.status_code == 200, view.text
    body = view.json()
    assert body["editable"] is True
    assert body["readonly_stamp"] == ""
    assert body["seal"] is None

    draft = client.post(
        f"/api/xchain/lock-intents/{intent['id']}/amount-draft",
        headers=h,
        json={"new_amount_wei": "710000000000000000", "reason": "镜像红测草案"},
    )
    assert draft.status_code == 200, draft.text
    assert draft.json()["status"] == "draft"
    # 草案不得改写正式锁额
    rows = client.get("/api/xchain/lock-intents", headers=h).json()
    row = next(x for x in rows if x["id"] == intent["id"])
    assert row["amount_wei"] == "700000000000000000"

    view2 = client.get(f"/api/xchain/lock-intents/{intent['id']}/amount-view", headers=h).json()
    assert view2["official_amount_wei"] == "700000000000000000"
    assert view2["pending_draft"]["new_amount_wei"] == "710000000000000000"
    assert view2["editable"] is True


def test_intents_view_renders_readonly_stamp_not_slider():
    src = INTENTS_VIEW.read_text(encoding="utf-8")
    # 释后金额栏只读戳，不可做成滑杆/可编辑控件
    assert "readonly_stamp" in src, "锁定意图页须接释后只读戳字段"
    assert "amount-view" in src or "amount_view" in src, "锁定意图页须取金额视图"
    assert 'type="range"' not in src, "禁止把只读戳做成滑杆"
    assert "type='range'" not in src, "禁止把只读戳做成滑杆"
    # 正式锁额列与草案列必须分写口（两个不同表头）
    assert "正式锁额" in src, "须显式列正式锁额"
    assert "审计影子草案" in src, "须显式列审计影子草案（分写口）"
    # 改额按钮须受 editable 门控，释后禁用
    assert re.search(r":disabled=\"[^\"]*editable", src) or "v-if=\"editable\"" in src, (
        "改额入口须受 editable 门控"
    )


def test_releases_view_shows_seal_crosscheck():
    src = RELEASES_VIEW.read_text(encoding="utf-8")
    assert "释后锁额只读戳" in src, "原链释放页须展示释后只读戳"
    assert "amount-view" in src or "amount_view" in src, "原链释放页须勾稽锁额对照"


def test_api_js_declares_lock_amount_endpoints():
    src = API_JS.read_text(encoding="utf-8")
    assert "amount-view" in src
    assert "amount-draft" in src
    assert "lock-amount" in src or "lock_amount" in src
