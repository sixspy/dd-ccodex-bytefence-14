import { bytesText, hexPreview } from "./format.js";

export const DecodePreview = {
  props: {
    preview: { type: Object, default: null },
    chunkBody: { type: String, default: "" },
    encoding: { type: String, default: "hex" },
  },
  emits: ["run-preview", "oneshot"],
  methods: {
    bytesText,
    hexPreview,
    emitPreview() {
      this.$emit("run-preview");
    },
    emitOneshot() {
      this.$emit("oneshot");
    },
  },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>解码预览</h2>
        <p>先预览 TLV 树与提取记录，再决定整包写入或继续流式投喂。</p>
      </header>
      <div class="preview-actions">
        <button type="button" @click="emitPreview">刷新预览</button>
        <button type="button" class="ghost" @click="emitOneshot">整包一次写入</button>
        <span class="num">正文 {{ hexPreview(chunkBody, 64) }}</span>
      </div>
      <div v-if="preview" class="preview-body">
        <p v-if="!preview.ok" class="reject-line">拒解：{{ preview.reason }}（{{ bytesText(preview.byte_len || preview.raw_len) }}）</p>
        <template v-else>
          <p>版本 {{ preview.version }} · TLV {{ preview.tlv_count }} · 记录 {{ (preview.records || []).length }}</p>
          <ul class="tree-list">
            <li v-for="(node, idx) in preview.tree || []" :key="idx">
              <span class="num">{{ node.label }}</span> len={{ node.len }}
              <pre v-if="node.json" class="json-block">{{ JSON.stringify(node.json, null, 2) }}</pre>
            </li>
          </ul>
        </template>
      </div>
      <p v-else class="muted">尚无预览结果</p>
    </section>
  `,
};