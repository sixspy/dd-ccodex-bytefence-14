import { bytesText, hexPreview, shortTime } from "./format.js";

export const IsolateDesk = {
  props: {
    drafts: { type: Array, default: () => [] },
    board: { type: Object, default: null },
  },
  methods: { bytesText, hexPreview, shortTime },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>隔离草稿台</h2>
        <p v-if="board">隔离合计 {{ board.total }} 条</p>
      </header>
      <ul class="reason-board" v-if="board && board.by_reason">
        <li v-for="item in board.by_reason" :key="item.reason">
          {{ item.label }} × {{ item.count }}
        </li>
      </ul>
      <table class="registry-table">
        <thead><tr><th>原因</th><th>会话</th><th>字节</th><th>预览</th><th>时间</th></tr></thead>
        <tbody>
          <tr v-for="d in drafts" :key="d.id">
            <td>{{ d.reason_label || d.reason }}</td>
            <td class="num">{{ d.session_code }}</td>
            <td>{{ bytesText(d.byte_len) }}</td>
            <td class="num">{{ hexPreview(d.hex_preview, 40) }}</td>
            <td>{{ shortTime(d.isolated_at) }}</td>
          </tr>
        </tbody>
      </table>
      <p v-if="!drafts.length" class="muted">暂无隔离草稿</p>
    </section>
  `,
};