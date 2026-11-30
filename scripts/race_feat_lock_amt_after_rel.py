"""锁额并发双请求脚本 — 双抢「释后锁额互斥」。

用法（本地起服务后）：
    python scripts/race_feat_lock_amt_after_rel.py \
        --base-url http://127.0.0.1:12413 --token <bearer> \
        --intent-id 12 --amount 111 --amount 222

脚本同时提供 run_race(client, headers, intent_id, amounts)，测试用 TestClient 注入，
保证「红测 / 并发脚本」同源。败方禁伪装终局放行，争用痕单列到
/api/audit/lock-amount-contention。
"""
from __future__ import annotations

import argparse
import json as json_mod
import threading
import time
import urllib.error
import urllib.request


class _LiveClient:
    """urllib 薄适配，接口与 TestClient.post 对齐。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def post(self, path: str, headers=None, json=None):  # noqa: A002
        payload = json_mod.dumps(json or {}).encode("utf-8")
        req = urllib.request.Request(
            self.base_url + path,
            data=payload,
            method="POST",
            headers={"Content-Type": "application/json", **(headers or {})},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return _Resp(resp.status, resp.read())
        except urllib.error.HTTPError as exc:
            return _Resp(exc.code, exc.read())


class _Resp:
    def __init__(self, status: int, raw: bytes):
        self.status_code = status
        self._raw = raw

    def json(self):
        try:
            return json_mod.loads(self._raw.decode("utf-8") or "{}")
        except json_mod.JSONDecodeError:
            return {"raw": self._raw.decode("utf-8", "replace")}


def run_race(client, headers: dict, intent_id: int, amounts: list[str]) -> dict:
    """两路并发抢「释后锁额互斥」；返回两路结果与脚本侧异常。"""
    assert len(amounts) == 2, "双请求脚本须两笔金额"
    out: list = [None, None]
    errs: list = [None, None]
    barrier = threading.Barrier(2)

    def call(i: int) -> None:
        try:
            barrier.wait(timeout=10)
            resp = client.post(
                f"/api/xchain/lock-intents/{intent_id}/amount-draft",
                headers=headers,
                json={"new_amount_wei": amounts[i], "reason": f"race_feat_lock_amt_after_rel-{i}"},
            )
            out[i] = {"status": resp.status_code, "body": resp.json()}
        except Exception as exc:  # noqa: BLE001 - 脚本须回收线程异常
            errs[i] = repr(exc)

    threads = [threading.Thread(target=call, args=(i,), daemon=True) for i in range(2)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=30)
    return {"results": out, "errors": errs, "captured_at": time.time()}


def main() -> int:
    ap = argparse.ArgumentParser(description="锁额并发双请求 — 释后锁额互斥")
    ap.add_argument("--base-url", default="http://127.0.0.1:12413")
    ap.add_argument("--token", required=True)
    ap.add_argument("--intent-id", type=int, required=True)
    ap.add_argument("--amount", action="append", required=True)
    args = ap.parse_args()

    client = _LiveClient(args.base_url)
    race = run_race(client, {"Authorization": f"Bearer {args.token}"}, args.intent_id, args.amount)
    statuses = sorted(r["status"] for r in race["results"] if r)
    verdict = "single-winner" if statuses == [200, 409] else "contention-broken"
    print(json_mod.dumps({"race": race, "statuses": statuses, "verdict": verdict}, ensure_ascii=False, indent=2))
    return 0 if verdict == "single-winner" else 1


if __name__ == "__main__":
    raise SystemExit(main())
