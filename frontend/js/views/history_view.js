const BGHistoryView = {
  props: ["refreshKey"],
  data() {
    return { timeline: null, error: '', lockAmount: null };
  },
  computed: {
    sealRows() {
      const t = this.timeline || {};
      return (t.changes || []).filter(c => c.field_name === 'amount_seal' || c.field_name === 'amount_wei');
    },
  },
  template: `
    <section class="panel bridge-panel">
      <header class="panel-head">
        <h2>沿革审计</h2>
        <p class="hint">跨链桥铸赎守卫 · 沿革审计视图 · 释后锁额与意图册双写联查</p>
      </header>

      <details class="help-block">
        <summary>守卫口径 · 释后锁额追记</summary>
        <p>本条只叙释放后仍改锁额：正式锁额栏释后只读，拒写与只读戳对照须入沿革；改额草案单列，不得混入正式锁额。</p>
        <p>释后锁额与意图册须双写联查：释放完结落只读戳沿革，草案随审计档另记。禁滑杆改数，禁邻线积分夹句。</p>
      </details>
      <p v-if="error" class="err">{{ error }}</p>

      <h3>释后锁额沿革</h3>
      <ul class="dense" v-if="sealRows.length">
        <li v-for="c in sealRows" :key="c.id">
          {{ c.entity_type }}#{{ c.entity_id }} · {{ c.field_name }} · {{ c.old_value }} → {{ c.new_value }}
        </li>
      </ul>
      <p v-else class="hint">暂无释后锁额沿革</p>

      <h3>审计</h3>
      <ul class="dense"><li v-for="a in (timeline ? timeline.audits : [])" :key="a.id">{{ a.action }} · {{ a.target }}</li></ul>
      <h3>沿革</h3>
      <ul class="dense"><li v-for="c in (timeline ? timeline.changes : [])" :key="c.id">{{ c.entity_type }}#{{ c.entity_id }}</li></ul>
    </section>
  `,
  async mounted() { await this.load(); },
  watch: { refreshKey() { this.load(); } },
  methods: {
    async load() {
      try {
        this.timeline = await BridgeAPI.timeline();
        this.error = '';
      } catch (e) { this.error = e.message; }
    },
  },
};

