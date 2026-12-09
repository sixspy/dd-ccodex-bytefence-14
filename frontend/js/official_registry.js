import { recordLine, shortTime } from "./format.js";

export const OfficialRegistry = {
  props: {
    records: { type: Array, default: () => [] },
    stats: { type: Object, default: null },
    summary: { type: Object, default: null },
  },
  methods: { recordLine, shortTime },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>正式记录册</h2>
        <p v-if="stats">共 {{ stats.record_total }} 条 · 在开会话 {{ stats.open_sessions }}</p>
      </header>
      <div class="stats-row" v-if="summary">
        <span>本席官方 {{ summary.official_count }}</span>
        <span>拒收 {{ summary.reject_count }}</span>
        <span>隔离 {{ summary.isolated_count }}</span>
        <span>通过率 {{ summary.ratio_ok }}%</span>
      </div>
      <table class="registry-table">
        <thead><tr><th>块号</th><th>记录</th><th>会话</th><th>时间</th><th>摘要</th></tr></thead>
        <tbody>
          <tr v-for="r in records" :key="r.id">
            <td class="num">
              <span v-if="r.block_no != null" class="block-no-chip">B{{ r.block_no }}</span>
              <span v-else class="muted">—</span>
            </td>
            <td>{{ recordLine(r) }}</td>
            <td class="num">{{ r.session_code }}</td>
            <td>{{ shortTime(r.decoded_at) }}</td>
            <td>{{ r.body_preview }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!records.length" class="muted">正式册暂无记录</p>
    </section>
  `,
};