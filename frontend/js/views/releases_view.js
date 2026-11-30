const BGReleasesView = {
  props: ["refreshKey"],
  data() {
    return { rows: [], error: '', note: '', filter: '', crosschecks: {} };
  },
  computed: {
    filtered() {
      if (!this.filter) return this.rows;
      const f = this.filter.toLowerCase();
      return this.rows.filter(r => JSON.stringify(r).toLowerCase().includes(f));
    },
  },
  template: `
    <section class="panel bridge-panel">
      <header class="panel-head">
        <h2>原链释放</h2>
        <p class="hint">跨链桥铸赎守卫 · 原链释放视图 · 释后只读戳复核</p>
        <input class="filter" v-model="filter" placeholder="筛选关键字…" />
      </header>

      <details class="help-block">
        <summary>守卫口径 · 释后锁额只读戳复核</summary>
        <p>释放完结与「释后锁额只读戳」同事务落库；本页将只读戳与锁定意图正式锁额逐字勾稽。</p>
        <p>释后锁额只读戳一经落库，锁定金额栏即当班锁死：禁释后再改额，禁锁定意图页滑杆改数。</p>
        <ul>
          <li>只读戳与释放完结同事务勾稽（seal = release_order_id）</li>
          <li>勾稽不合即红：勾稽桩线须单列，禁邻线积分夹句</li>
          <li>空桩：终局性预言机桥、合规筛查桥返回 501</li>
        </ul>
      </details>
      <p v-if="error" class="err">{{ error }}</p>

      <table class="data-table" v-if="filtered.length">
        <thead>
          <tr>
            <th>释放号</th>
            <th>意图</th>
            <th>释后锁额只读戳</th>
            <th>锁定金额对照</th>
            <th>勾稽</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in filtered" :key="r.id">
            <td class="mono">{{ r.release_code }}</td>
            <td class="mono">#{{ r.intent_id }}</td>
            <td class="mono">{{ r.release_seal_code || '—' }}</td>
            <td class="mono">{{ r.sealed_amount_wei || '—' }}</td>
            <td>
              <span v-if="checkOf(r.intent_id) && checkOf(r.intent_id).ok" class="stamp-ok">勾稽齐套</span>
              <span v-else-if="checkOf(r.intent_id)" class="stamp-bad">勾稽不合 · 只读戳 / 锁额对照</span>
              <span v-else class="muted">—</span>
            </td>
            <td>{{ r.status }}</td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">暂无记录</p>
    </section>
  `,
  async mounted() { await this.reload(); },
  watch: { refreshKey() { this.reload(); } },
  methods: {
    checkOf(intentId) { return this.crosschecks[intentId]; },
    async reload() {
      try {
        this.rows = await BridgeAPI.list_releases();
        await this.loadCrosschecks();
        this.error = '';
      } catch (e) { this.error = e.message; }
    },
    async loadCrosschecks() {
      const seen = new Set();
      const map = {};
      for (const r of this.rows) {
        if (seen.has(r.intent_id)) continue;
        seen.add(r.intent_id);
        try {
          const view = await BridgeAPI.intent_amount_view(r.intent_id);
          map[r.intent_id] = view.crosscheck;
        } catch (e) { /* 单行勾稽失败不阻塞整页 */ }
      }
      this.crosschecks = map;
    },
  },
};

