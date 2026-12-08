import { bytesText, hexPreview, shortTime } from "./format.js";

export const IngestDesk = {
  props: {
    session: { type: Object, default: null },
    samples: { type: Array, default: () => [] },
    buffers: { type: Array, default: () => [] },
    lastIngest: { type: Object, default: null },
    chunkBody: { type: String, default: "" },
    encoding: { type: String, default: "hex" },
    streamId: { type: String, default: "ui-stream" },
  },
  emits: ["send-chunk", "load-sample"],
  computed: {
    bufferLines() {
      return this.buffers.map(
        (b) => `流 ${b.stream_id} 余 ${b.buf_len} 字节 · ${shortTime(b.updated_at)}`,
      );
    },
  },
  methods: {
    bytesText,
    hexPreview,
    emitSend() {
      this.$emit("send-chunk", {
        body: this.chunkBody,
        encoding: this.encoding,
        stream_id: this.streamId,
      });
    },
    pickSample(s) {
      this.$emit("load-sample", s);
    },
  },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>样本投喂台</h2>
        <p v-if="session">会话 {{ session.session_code }} · {{ session.label }}</p>
      </header>
      <div class="assemble-grid">
        <div class="assemble-form">
          <label><span>流标识</span><input :value="streamId" @input="$emit('update:streamId', $event.target.value)" /></label>
          <label><span>编码</span>
            <select :value="encoding" @change="$emit('update:encoding', $event.target.value)">
              <option value="hex">十六进制</option>
              <option value="base64">Base64</option>
            </select>
          </label>
          <label class="wide-field"><span>样本正文</span>
            <textarea :value="chunkBody" rows="6" @input="$emit('update:chunkBody', $event.target.value)"></textarea>
          </label>
          <button type="button" @click="emitSend">追加投喂字节</button>
        </div>
        <div class="assemble-side">
          <h3>样本目录</h3>
          <ul class="sample-list">
            <li v-for="s in samples" :key="s.sample_code">
              <button type="button" class="linkish" @click="pickSample(s)">
                {{ s.sample_code }} · {{ s.badge }}
              </button>
              <span class="num">{{ hexPreview(s.hex_preview, 32) }}</span>
            </li>
          </ul>
          <h3>半包缓冲</h3>
          <ul><li v-for="(line, idx) in bufferLines" :key="idx">{{ line }}</li></ul>
          <div v-if="lastIngest" class="ingest-result">
            <p>追加 {{ lastIngest.appended }} 字节，正式帧 {{ lastIngest.frames_ok }}</p>
            <p v-if="lastIngest.rejects && lastIngest.rejects.length">拒收 {{ lastIngest.rejects.length }} 段</p>
            <p>缓冲 {{ lastIngest.buffer_len }} 字节</p>
          </div>
        </div>
      </div>
    </section>
  `,
};