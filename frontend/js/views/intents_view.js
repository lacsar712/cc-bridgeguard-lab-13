const BGIntentsView = {
  props: ["refreshKey"],
  data() {
    return {
      rows: [],
      error: '',
      note: '',
      filter: '',
      drafts: {},
      views: {},
      draftInput: '',
      draftReason: '',
    };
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
        <h2>锁定意图</h2>
        <p class="hint">跨链桥铸赎守卫 · 锁定意图视图 · 释后锁额只读</p>
        <input class="filter" v-model="filter" placeholder="筛选关键字…" />
      </header>

      <details class="help-block">
        <summary>守卫口径 · 释放完成后禁止再改锁定金额</summary>
        <p>锁定意图一旦原链释放完结，即同事务落「释后锁额只读戳」。此后正式锁额栏整笔拒写，只读戳与锁额须逐字勾稽。</p>
        <p>改额意图只落 <b>审计影子金额草案</b>，草案与正式锁额分写口；仅审计升正才允许覆盖正式锁额，释后升正一律拒写。</p>
        <ul>
          <li>释后锁额互斥：同一意图同时只许一笔待审草案，败方不得伪装终局放行</li>
          <li>金额栏只读为戳，非滑杆；禁滑杆改数、禁释后再改额</li>
          <li>争用痕单列：审计 → 释后锁额争用</li>
        </ul>
      </details>
      <p v-if="error" class="err">{{ error }}</p>
      <p v-if="note" class="hint">{{ note }}</p>

      <table class="data-table" v-if="filtered.length">
        <thead>
          <tr>
            <th>意图</th>
            <th>正式锁额</th>
            <th>释后只读戳</th>
            <th>审计影子草案</th>
            <th>状态</th>
            <th>改额口</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in filtered" :key="r.id">
            <td class="mono">{{ r.intent_code }}</td>
            <td class="mono">
              {{ r.amount_wei }}
              <span v-if="roStamp(r)" class="stamp-readonly">🔒 {{ roStamp(r) }} {{ r.release_seal_code }}</span>
            </td>
            <td>
              <span v-if="roStamp(r)" class="stamp-readonly">{{ r.release_seal_code }} · 只读</span>
              <span v-else class="muted">未释放 · 可经草案改额</span>
            </td>
            <td>
              <span v-if="draftOf(r.id)" class="draft-chip">
                草案 {{ draftOf(r.id).new_amount_wei }}（{{ draftOf(r.id).status }}）
              </span>
              <span v-else class="muted">无待审草案</span>
            </td>
            <td>{{ r.status }}</td>
            <td>
              <span v-if="!editable(r)" class="stamp-readonly">释后锁额只读戳 · 改额口关闭</span>
              <button
                v-else-if="draftOf(r.id)"
                type="button"
                :disabled="!editable(r) || !!draftOf(r.id)"
                title="释后锁额互斥：待审草案占用中"
              >待审草案占用</button>
              <button v-else type="button" :disabled="!editable(r)" @click="draftFor(r)">落审计草案</button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="hint">暂无记录</p>

      <div class="draft-box" v-if="draftInput">
        <h3>新增审计影子金额草案</h3>
        <p class="hint">草案只落审计影子金额，正式锁额零改；仅审计升正才允许覆盖正式锁额。</p>
        <input v-model="draftInput.new_amount_wei" placeholder="新金额（wei）" />
        <input v-model="draftInput.reason" placeholder="改额理由（写入审计）" />
        <button type="button" @click="submitDraft">提交草案</button>
        <button type="button" class="ghost" @click="draftInput = ''">取消</button>
      </div>
    </section>
  `,
  async mounted() { await this.reload(); },
  watch: { refreshKey() { this.reload(); } },
  methods: {
    async reload() {
      try {
        this.rows = await BridgeAPI.list_intents();
        await this.loadDrafts();
        this.error = '';
      } catch (e) { this.error = e.message; }
    },
    async loadDrafts() {
      const pending = this.rows.filter(r => !r.amount_readonly);
      const map = {};
      const views = {};
      for (const r of pending) {
        try {
          const view = await BridgeAPI.intent_amount_view(r.id);
          views[r.id] = view;
          if (view.pending_draft) map[r.id] = view.pending_draft;
        } catch (e) { /* 单行视图失败不阻塞整页 */ }
      }
      this.drafts = map;
      this.views = views;
    },
    draftOf(id) { return this.drafts[id]; },
    editable(r) { return !r.amount_readonly; },
    roStamp(r) {
      const v = this.views[r.id];
      if (v && v.readonly_stamp) return v.readonly_stamp;
      return r.amount_readonly ? '释后锁额只读戳' : '';
    },
    draftFor(r) {
      this.draftInput = { id: r.id, new_amount_wei: '', reason: '' };
      this.note = '';
    },
    async submitDraft() {
      const d = this.draftInput;
      if (!d || !d.new_amount_wei) { this.note = '请填写新金额'; return; }
      try {
        await BridgeAPI.draft_lock_amount(d.id, d.new_amount_wei, d.reason);
        this.note = '草案已落审计影子金额；正式锁额未改';
        this.draftInput = '';
        await this.reload();
      } catch (e) {
        this.note = e.message;
        await this.reload();
      }
    },
  },
};
