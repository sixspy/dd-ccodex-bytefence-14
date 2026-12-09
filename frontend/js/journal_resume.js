import { request } from "./api.js";
import { shortTime } from "./format.js";

/**
 * 切口 14 · 解码日志恢复台（甲路径 A_freeze_monotonic）。
 * 所有动作都打真实后端：演练布置半写现场 / 拉起恢复 / 八路并发争用；
 * 绿灯只来自后端三面核对结果，前端不自行判定齐套。
 */
export const JournalResumePanel = {
  props: {
    token: { type: String, default: "" },
    sessionCode: { type: String, default: "" },
  },
  emits: ["changed"],
  data() {
    return {
      state: null,
      lastReport: null,
      contend: null,
      busy: false,
      action: "",
      notice: "",
      error: "",
      hintBlock: "",
      knownBlock: 0,
    };
  },
  computed: {
    gate() {
      return this.lastReport?.surfaces || this.state?.live_gate || null;
    },
    reportGreen() {
      if (this.lastReport) return !!this.lastReport.green;
      return !!this.state?.green;
    },
    torn() {
      return this.lastReport?.torn_tail || this.state?.scan?.torn || null;
    },
    wallMs() {
      return this.lastReport?.recovery_wall_ms ?? this.state?.hwm?.last_recover_ms ?? null;
    },
    budgetMs() {
      return this.lastReport?.budget_limit_ms ?? this.state?.budget_ms ?? 5000;
    },
    budgetPct() {
      const w = Number(this.wallMs) || 0;
      const b = Number(this.budgetMs) || 1;
      return Math.max(4, Math.min(100, (w / b) * 100));
    },
    draftId() {
      return this.lastReport?.quarantined_draft_id ?? this.state?.hwm?.torn_draft_id ?? null;
    },
  },
  watch: {
    sessionCode() {
      this.state = null;
      this.lastReport = null;
      this.contend = null;
      this.notice = "";
      this.error = "";
      this.refresh();
    },
  },
  mounted() {
    this.refresh();
  },
  methods: {
    shortTime,
    async refresh() {
      if (!this.token || !this.sessionCode) return;
      try {
        this.state = await request(
          `/api/fence/persist/journal/${encodeURIComponent(this.sessionCode)}`,
          { token: this.token },
        );
      } catch (err) {
        this.error = err.message || "日志状态读取失败";
      }
    },
    async runAction(name, path, body, successText) {
      if (this.busy) return null;
      this.busy = true;
      this.action = name;
      this.error = "";
      this.notice = "";
      try {
        const res = await request(path, { method: "POST", token: this.token, body });
        this.lastReport = res;
        this.notice = res.detail || successText || "操作完成";
        if (res.known_last_block) this.knownBlock = res.known_last_block;
        await this.refresh();
        this.$emit("changed");
        return res;
      } catch (err) {
        this.error = err.message || "请求失败";
        return null;
      } finally {
        this.busy = false;
        this.action = "";
      }
    },
    arm() {
      return this.runAction(
        "arm",
        "/api/fence/persist/decode-journal/drill",
        { session_code: this.sessionCode, confirmed: 6, reset: true },
        "半写现场已布置",
      );
    },
    recover() {
      let hint = Number(this.hintBlock);
      if (!Number.isFinite(hint) || this.hintBlock === "") {
        hint = this.knownBlock || 0;
      }
      return this.runAction(
        "recover",
        "/api/fence/persist/decode-journal/recover",
        { session_code: this.sessionCode, last_block: hint },
        "恢复完成",
      );
    },
    async contendRun() {
      const res = await this.runAction(
        "contend",
        "/api/fence/persist/decode-journal/contend",
        { session_code: this.sessionCode, workers: 8 },
        "争用压测完成",
      );
      if (res) this.contend = res;
    },
    chipClass(ok) {
      return ok ? "jr-chip ok" : "jr-chip bad";
    },
    msText(v) {
      return v === null || v === undefined ? "—" : `${Number(v).toFixed(1)} ms`;
    },
    hexShort(text, max = 40) {
      const clean = (text || "").replace(/\s/g, "");
      return clean.length > max ? `${clean.slice(0, max)}…` : clean;
    },
  },
  template: `
    <section class="desk-panel jr-panel">
      <header class="panel-head">
        <h2>解码日志恢复台 · bytefence-14</h2>
        <p>
          <span class="policy-badge">当班口径：甲路径 A_freeze_monotonic</span>
          半写恢复后确认块号冻结在断点前最大值，正式册拒绝更小货号覆盖已成行；
          齐套绿须确认序持久面 / 正式记录册 / 恢复齐套面三面同时达标。
        </p>
      </header>

      <div class="jr-actions">
        <button type="button" :disabled="busy" @click="arm">① 演练：布置半写掐断现场</button>
        <label class="jr-hint">
          拉起前已知末块
          <input v-model="hintBlock" type="number" min="0" placeholder="如 6；回退试 3" />
        </label>
        <button type="button" class="primary" :disabled="busy" @click="recover">② 拉起恢复（甲·冻结）</button>
        <button type="button" class="ghost" :disabled="busy" @click="contendRun">③ 八路并发争用</button>
        <span v-if="busy" class="jr-busy">执行中… {{ action }}</span>
      </div>
      <p v-if="notice" class="jr-notice">{{ notice }}</p>
      <p v-if="error" class="error-line">{{ error }}</p>

      <div v-if="state" class="jr-grid">
        <div class="jr-card jr-block-card">
          <h3>确认块号（只许单调向前）</h3>
          <div class="jr-block-row">
            <div>
              <p class="jr-label">断点前持久最大值</p>
              <p class="jr-big num">{{ state.confirmed_block }}</p>
            </div>
            <span class="jr-arrow">→</span>
            <div>
              <p class="jr-label">拉起后确认值</p>
              <p class="jr-big num" :class="{ regressed: lastReport && lastReport.confirmed_block < state.confirmed_block }">
                {{ lastReport ? lastReport.confirmed_block : state.confirmed_block }}
              </p>
            </div>
          </div>
          <p class="muted">
            WAL 完整帧 {{ state.scan.frame_count }} 帧 · 文件高水位 {{ state.scan.file_hwm_block }}
            · 恢复次数 {{ state.hwm ? state.hwm.recover_count : 0 }}
            · 拒绝回缩 {{ state.hwm ? state.hwm.regression_refused : 0 }} 次
          </p>
        </div>

        <div class="jr-card">
          <h3>恢复齐套面</h3>
          <p class="jr-light" :class="reportGreen ? 'green' : 'red'">
            {{ reportGreen ? '● 齐套绿（三面核对通过）' : '○ 未亮绿（存在未达标面）' }}
          </p>
          <p class="muted">状态：{{ lastReport ? lastReport.status : state.status }}</p>
          <p class="muted">恢复墙钟 {{ msText(wallMs) }} / 预算 {{ budgetMs }} ms</p>
          <div class="jr-budget"><div :style="{ width: budgetPct + '%' }" :class="{ over: (wallMs||0) > budgetMs }"></div></div>
        </div>

        <div class="jr-card jr-surfaces">
          <h3>三面核对</h3>
          <ul class="jr-chip-list">
            <li :class="chipClass(gate && gate.confirmation_persistence && gate.confirmation_persistence.ok)">
              确认序持久面
              <span class="jr-chip-text">{{ gate ? (gate.confirmation_persistence.ok ? '达标' : '不达标') : '—' }}</span>
            </li>
            <li :class="chipClass(gate && gate.official_registry && gate.official_registry.ok)">
              正式记录册
              <span class="jr-chip-text">{{ gate ? (gate.official_registry.ok ? '达标' : '不达标') : '—' }}</span>
            </li>
            <li :class="chipClass(gate && gate.recovery_complete && gate.recovery_complete.ok)">
              恢复齐套面
              <span class="jr-chip-text">{{ gate ? (gate.recovery_complete.ok ? '达标' : '不达标') : '—' }}</span>
            </li>
          </ul>
          <ul v-if="gate && gate.reasons && gate.reasons.length" class="jr-reasons">
            <li v-for="(r, i) in gate.reasons" :key="i">{{ r }}</li>
          </ul>
        </div>

        <div class="jr-card">
          <h3>半写残帧（隔离痕迹）</h3>
          <template v-if="torn">
            <p class="reject-line">{{ torn.reason }}</p>
            <p class="muted num">offset={{ torn.offset }} · 残 {{ torn.partial_len || torn.available_bytes }} B
              · 声明块 {{ torn.declared_block ?? '—' }}</p>
            <p class="num jr-hex">{{ hexShort(torn.partial_hex, 64) }}</p>
            <p class="muted">已入隔离草稿台 #{{ draftId ?? '待恢复' }}（指纹去重）</p>
          </template>
          <p v-else class="muted">当前日志尾部无半写残帧（可点①重新布置）</p>
        </div>

        <div class="jr-card jr-table-card">
          <h3>正式册块行（恢复后 id 稳定，不覆盖旧行）</h3>
          <table class="registry-table jr-table">
            <thead><tr><th>块号</th><th>正式行 id</th><th>记录</th></tr></thead>
            <tbody>
              <tr v-for="r in state.official_blocks" :key="r.id">
                <td class="num"><strong>{{ r.block_no }}</strong></td>
                <td class="num">{{ r.id }}</td>
                <td>{{ r.record_id }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="jr-card jr-events-card">
          <h3>恢复事件流</h3>
          <ul class="jr-events">
            <li v-for="e in state.events" :key="e.id">
              <span class="num">{{ shortTime(e.created_at) }}</span>
              <span class="jr-evt-type">{{ e.event_type }}</span>
              <span class="muted">{{ e.from_block ?? '—' }}→{{ e.to_block ?? '—' }}</span>
              <span class="jr-evt-detail">{{ e.detail }}</span>
            </li>
            <li v-if="!state.events.length" class="muted">暂无事件</li>
          </ul>
        </div>

        <div v-if="contend" class="jr-card jr-contend">
          <h3>争用压测结果（{{ contend.workers }} 路并发恢复）</h3>
          <p :class="contend.passed ? 'jr-pass' : 'jr-fail'">{{ contend.detail }}</p>
          <table class="registry-table jr-table">
            <thead><tr><th>worker</th><th>上报末块</th><th>确认块</th><th>耗时</th><th>拒回缩</th></tr></thead>
            <tbody>
              <tr v-for="c in contend.calls" :key="c.worker">
                <td class="num">{{ c.worker }}</td>
                <td class="num">{{ c.sent_last_block ?? '—' }}</td>
                <td class="num"><strong>{{ c.confirmed_block }}</strong></td>
                <td class="num">{{ msText(c.wall_ms) }}</td>
                <td>{{ c.refused_hint ? '是' : '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <p v-else class="muted">正在读取日志恢复状态…</p>
    </section>
  `,
};
