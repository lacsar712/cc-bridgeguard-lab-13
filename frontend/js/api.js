window.BridgeAPI = (function () {
  const KEY = "bridgeguard_token";
  function token() { return localStorage.getItem(KEY) || ''; }
  function setToken(t) { localStorage.setItem(KEY, t || ''); }
  async function req(path, opts) {
    opts = opts || {};
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    const t = token();
    if (t) headers.Authorization = "Bearer " + t;
    const res = await fetch(path, Object.assign({}, opts, { headers }));
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = { raw: text }; }
    if (!res.ok) {
      const err = new Error((data && data.detail) || res.statusText);
      err.status = res.status;
      throw err;
    }
    return data;
  }
  return {
    getToken: token, setToken,
    login: (u,p) => req('/api/auth/login', { method: 'POST', body: JSON.stringify({username:u,password:p}) }),
    me: () => req('/api/auth/me'),
    logout: () => req('/api/auth/logout', { method: 'POST' }),
    health: () => req('/api/health'),
dashboard: () => req('/api/dashboard'),
    timeline: () => req('/api/history/timeline'),
    stubs: () => req('/api/stubs'),
    callStub: (key) => req('/api/stubs/' + key, { method: 'POST' }),
    list_chains: () => req('/api/xchain/chains'),
    list_bridges: () => req('/api/xchain/bridges'),
    list_intents: () => req('/api/xchain/lock-intents'),
    intent_amount_view: (id) => req('/api/xchain/lock-intents/' + id + '/amount-view'),
    write_lock_amount: (id, amount, reason) => req('/api/xchain/lock-intents/' + id + '/amount', { method: 'POST', body: JSON.stringify({ amount_wei: amount, reason: reason || '' }) }),
    draft_lock_amount: (id, newAmount, reason) => req('/api/xchain/lock-intents/' + id + '/amount-draft', { method: 'POST', body: JSON.stringify({ new_amount_wei: newAmount, reason: reason || '' }) }),
    promote_lock_amount: (id, draftId, reason) => req('/api/xchain/lock-intents/' + id + '/amount-draft/' + draftId + '/promote', { method: 'POST', body: JSON.stringify({ reason: reason || '' }) }),
    lock_amount_history: (id) => req('/api/history/lock-amount/' + id),
    list_lock_amount_audits: () => req('/api/audit/lock-amounts'),
    list_lock_amount_contention: () => req('/api/audit/lock-amount-contention'),
    list_witnesses: () => req('/api/xchain/witnesses'),
    list_mints: () => req('/api/xchain/mint-vouchers'),
    list_challenges: () => req('/api/xchain/challenge-locks'),
    list_redeems: () => req('/api/xchain/redeem-books'),
    list_releases: () => req('/api/xchain/origin-releases'),
    list_relayers: () => req('/api/xchain/relayers'),
    list_reconcile: () => req('/api/xchain/reconcile/runs'),
    list_risk: () => req('/api/xchain/risk/flags'),
    list_locks: () => req('/api/locks'),
    list_audit: () => req('/api/audit'),
  };
})();
