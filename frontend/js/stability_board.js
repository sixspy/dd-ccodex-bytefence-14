import { bytesText, flagChip, kbText, msText } from "./format.js";

export const StabilityBoard = {
  props: {
    snapshot: { type: Object, default: null },
  },
  computed: {
    flags() {
      return (this.snapshot && this.snapshot.budget) || {};
    },
    jr() {
      return (this.snapshot && this.snapshot.journal_recovery) || null;
    },
    jrCanonical() {
      return (this.jr && this.jr.canonical) || null;
    },
  },
  methods: { bytesText, kbText, msText, flagChip },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>内存与稳定看板</h2>
        <p>解码堆、尖峰与首包延迟；齐套绿须与堆占用同屏核对。</p>
      </header>
      <div v-if="snapshot" class="perf-grid">
        <div class="perf-card">
          <h3>解码堆</h3>
          <p class="big num">{{ kbText(snapshot.decode_heap_kb) }}</p>
          <p>{{ flagChip(flags.heap_ok, '在阈内', '越阈') }}</p>
        </div>
        <div class="perf-card">
          <h3>尖峰堆</h3>
          <p class="big num">{{ kbText(snapshot.peak_heap_kb) }}</p>
          <p>{{ flagChip(flags.peak_ok, '在阈内', '越阈') }}</p>
        </div>
        <div class="perf-card">
          <h3>首包</h3>
          <p class="big num">{{ msText(snapshot.ttfb_ms) }}</p>
          <p>{{ flagChip(flags.ttfb_ok, '达标', '偏慢') }}</p>
        </div>
        <div class="perf-card">
          <h3>齐套绿</h3>
          <p class="big">{{ snapshot.budget_green ? '已亮' : '未亮' }}</p>
          <p>稳定分 {{ snapshot.stability }}</p>
        </div>
        <p class="wide-note">已解码样本 {{ snapshot.samples_decoded }} · 拒收 {{ snapshot.rejects_count }} · 载荷 {{ bytesText(snapshot.payload_bytes) }}</p>
        <p class="wide-note muted">{{ snapshot.notes }}</p>

        <div v-if="jrCanonical" class="jr-banner" :class="jrCanonical.green ? 'is-green' : 'is-red'">
          <div class="jr-banner-main">
            <h3>解码日志恢复齐套 · {{ jrCanonical.session_code }}</h3>
            <p>
              口径 {{ jr.policy }} · 确认块 <strong class="num">{{ jrCanonical.confirmed_block }}</strong>
              · 恢复 {{ jrCanonical.recover_count }} 次 · 拒回缩 {{ jrCanonical.regression_refused }} 次
              · 墙钟 {{ msText(jrCanonical.recovery_wall_ms) }} / 预算 {{ jr.budget_ms }} ms
            </p>
          </div>
          <span class="jr-banner-light">{{ jrCanonical.green ? '恢复齐套绿' : '未齐套·红' }}</span>
        </div>
        <div v-if="jr && jr.sessions && jr.sessions.length > 1" class="jr-session-list">
          <span v-for="s in jr.sessions" :key="s.session_code" class="jr-session-pill" :class="s.green ? 'ok' : 'bad'">
            {{ s.session_code }} · B{{ s.confirmed_block }} · {{ s.green ? '绿' : '红' }}
          </span>
        </div>
      </div>
      <p v-else class="muted">尚无快照</p>
    </section>
  `,
};
