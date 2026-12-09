import { request } from "./api.js";
import { buildCutBody } from "./cut_actions.js";
import { pairText } from "./format.js";
import { LoginPanel } from "./login_view.js";
import { IngestDesk } from "./ingest_desk.js";
import { DecodePreview } from "./decode_preview.js";
import { OfficialRegistry } from "./official_registry.js";
import { IsolateDesk } from "./isolate_desk.js";
import { StabilityBoard } from "./stability_board.js";
import { PendingStrip } from "./pending_strip.js";
import { JournalResumePanel } from "./journal_resume.js";

const { createApp } = window.Vue;

const TOKEN_KEY = "fence_token";
const PROFILE_KEY = "fence_profile";

if (!window.Vue) {
  document.getElementById("app").textContent = "页面没能载入界面库";
} else {
  createApp({
    components: {
      LoginPanel,
      IngestDesk,
      DecodePreview,
      OfficialRegistry,
      IsolateDesk,
      StabilityBoard,
      PendingStrip,
      JournalResumePanel,
    },
    data() {
      return {
        token: sessionStorage.getItem(TOKEN_KEY) || "",
        profile: JSON.parse(sessionStorage.getItem(PROFILE_KEY) || "null"),
        view: "ingest",
        sessions: [],
        sessionCode: "",
        sessionDetail: null,
        samples: [],
        records: [],
        recordStats: null,
        sessionSummary: null,
        drafts: [],
        draftBoard: null,
        buffers: [],
        perf: null,
        cutList: [],
        chunkBody: "",
        encoding: "hex",
        streamId: "ui-stream",
        lastIngest: null,
        preview: null,
        error: "",
        pendingText: "",
        loading: false,
      };
    },
    computed: {
      views() {
        return [
          { id: "ingest", label: "样本投喂台" },
          { id: "preview", label: "解码预览" },
          { id: "official", label: "正式记录册" },
          { id: "isolate", label: "隔离草稿台" },
          { id: "stability", label: "内存与稳定看板" },
        ];
      },
      currentSession() {
        return this.sessions.find((s) => s.session_code === this.sessionCode) || null;
      },
    },
    mounted() {
      if (this.token) {
        this.bootstrap();
      }
    },
    methods: {
      pairText,
      authGone(err) {
        return err && (err.message === "未登录" || err.message === "会话失效");
      },
      async onEnter(profile) {
        this.token = profile.token;
        this.profile = profile;
        sessionStorage.setItem(TOKEN_KEY, profile.token);
        sessionStorage.setItem(PROFILE_KEY, JSON.stringify(profile));
        this.error = "";
        await this.bootstrap();
      },
      async leave() {
        try {
          await request("/api/fence/session/leave", { method: "POST", token: this.token });
        } catch (_err) {
          /* ignore */
        }
        this.token = "";
        this.profile = null;
        sessionStorage.removeItem(TOKEN_KEY);
        sessionStorage.removeItem(PROFILE_KEY);
      },
      async bootstrap() {
        this.loading = true;
        try {
          const [sessions, samples, book, perf, stats] = await Promise.all([
            request("/api/fence/sessions?open_only=true", { token: this.token }),
            request("/api/fence/samples", { token: this.token }),
            request("/api/fence/cuts", { token: this.token }),
            request("/api/fence/perf/snapshot", { token: this.token }),
            request("/api/fence/records/stats", { token: this.token }),
          ]);
          this.sessions = sessions;
          this.samples = samples;
          this.cutList = book.cuts;
          this.perf = perf;
          this.recordStats = stats;
          if (!this.sessionCode && sessions.length) {
            // 收工演示优先落到 bytefence-14 会话，五个页面同屏可见该现场。
            const wal14 = sessions.find((s) => s.session_code === "SMP-WAL-RESUME-14");
            this.sessionCode = (wal14 || sessions[0]).session_code;
          }
          if (this.sessionCode) {
            await this.loadSession(this.sessionCode);
          }
        } catch (err) {
          this.error = err.message;
          if (this.authGone(err)) {
            this.token = "";
          }
        } finally {
          this.loading = false;
        }
      },
      async loadSession(code) {
        this.sessionCode = code;
        this.pendingText = "";
        try {
          const [summary, records, drafts, board, buffers] = await Promise.all([
            request(`/api/fence/sessions/${code}/summary`, { token: this.token }),
            request(`/api/fence/records?session_code=${encodeURIComponent(code)}`, { token: this.token }),
            request(`/api/fence/isolated?session_code=${encodeURIComponent(code)}`, { token: this.token }),
            request("/api/fence/isolated/board", { token: this.token }),
            request(`/api/fence/buffers?session_code=${encodeURIComponent(code)}`, { token: this.token }),
          ]);
          this.sessionSummary = summary;
          this.records = records;
          this.drafts = drafts;
          this.draftBoard = board;
          this.buffers = buffers;
          this.sessionDetail = this.sessions.find((s) => s.session_code === code) || null;
        } catch (err) {
          this.error = err.message;
        }
      },
      loadSample(s) {
        if (s.hex_preview) {
          this.chunkBody = s.hex_preview.replace(/\s/g, "");
        }
        this.pendingText = `已载入样本 ${s.sample_code}`;
      },
      async sendChunk(payload) {
        if (!this.sessionCode) {
          return;
        }
        this.pendingText = "投喂中…";
        try {
          const result = await request("/api/fence/ingest/chunk", {
            method: "POST",
            token: this.token,
            body: {
              session_code: this.sessionCode,
              stream_id: payload.stream_id,
              body: payload.body,
              encoding: payload.encoding,
            },
          });
          this.lastIngest = result;
          this.pendingText = `缓冲 ${result.buffer_len} 字节，正式帧 ${result.frames_ok}`;
          await this.loadSession(this.sessionCode);
          this.perf = await request("/api/fence/perf/snapshot", { token: this.token });
        } catch (err) {
          this.pendingText = "";
          this.error = err.message;
        }
      },
      async runPreview() {
        if (!this.sessionCode || !this.chunkBody) {
          return;
        }
        this.preview = await request("/api/fence/decode/preview", {
          method: "POST",
          token: this.token,
          body: {
            session_code: this.sessionCode,
            body: this.chunkBody,
            encoding: this.encoding,
          },
        });
      },
      async oneshot() {
        if (!this.sessionCode || !this.chunkBody) {
          return;
        }
        const result = await request("/api/fence/ingest/oneshot", {
          method: "POST",
          token: this.token,
          body: {
            session_code: this.sessionCode,
            body: this.chunkBody,
            encoding: this.encoding,
          },
        });
        this.pendingText = result.ok ? "整包已写入正式册" : `拒写：${result.reason}`;
        await this.loadSession(this.sessionCode);
      },
      async onJournalChanged() {
        // WAL 面板动作后，同步刷新正式记录册/隔离台/看板等所有读面。
        if (this.sessionCode) {
          await this.loadSession(this.sessionCode);
        }
        try {
          this.perf = await request("/api/fence/perf/snapshot", { token: this.token });
        } catch (_err) {
          /* 看板刷新失败不阻塞 */
        }
      },
      async fireCut(cut) {
        // 切口 14 由“解码日志恢复台”面板承载完整甲口径流程（含三面核对与争用）。
        if (cut.cut === 14) {
          this.view = "stability";
          await this.$nextTick();
          if (this.$refs.journalPanel) {
            await this.$refs.journalPanel.recover();
          }
          return;
        }
        const path = cut.path;
        const body = buildCutBody(cut.cut, this.sessionCode, this.streamId);
        const needAuth = cut.cut !== 15 || true;
        try {
          const res = await request(path, {
            method: "POST",
            body,
            token: needAuth ? this.token : undefined,
          });
          this.pendingText = res.detail || "切口待写";
        } catch (err) {
          this.error = err.message;
        }
      },
    },
    template: `
      <login-panel v-if="!token" @enter="onEnter" />
      <div v-else class="workspace">
        <header class="topbar">
          <div class="brand">畸形字节流对抗编解码台</div>
          <nav class="tabs">
            <button
              v-for="tab in views"
              :key="tab.id"
              type="button"
              :class="{ active: view === tab.id }"
              @click="view = tab.id"
            >{{ tab.label }}</button>
          </nav>
          <div class="run-pick">
            <label>会话
              <select :value="sessionCode" @change="loadSession($event.target.value)">
                <option v-for="s in sessions" :key="s.session_code" :value="s.session_code">
                  {{ s.session_code }} · {{ s.label }}
                </option>
              </select>
            </label>
            <span class="operator">{{ profile?.display_name }}</span>
            <button type="button" class="ghost" @click="leave">退出</button>
          </div>
        </header>
        <p class="error-line" v-if="error">{{ error }}</p>
        <pending-strip :text="pendingText" :cuts="cutList" />
        <main class="main-stage" v-show="!loading">
          <ingest-desk
            v-show="view === 'ingest'"
            :session="currentSession"
            :samples="samples"
            :buffers="buffers"
            :last-ingest="lastIngest"
            v-model:chunkBody="chunkBody"
            v-model:encoding="encoding"
            v-model:streamId="streamId"
            @send-chunk="sendChunk"
            @load-sample="loadSample"
          />
          <decode-preview
            v-show="view === 'preview'"
            :preview="preview"
            :chunk-body="chunkBody"
            :encoding="encoding"
            @run-preview="runPreview"
            @oneshot="oneshot"
          />
          <official-registry
            v-show="view === 'official'"
            :records="records"
            :stats="recordStats"
            :summary="sessionSummary"
          />
          <isolate-desk
            v-show="view === 'isolate'"
            :drafts="drafts"
            :board="draftBoard"
          />
          <stability-board v-show="view === 'stability'" :snapshot="perf" />
          <journal-resume-panel
            v-show="view === 'stability'"
            ref="journalPanel"
            :token="token"
            :session-code="sessionCode"
            @changed="onJournalChanged"
          />
        </main>
        <aside class="cut-dock" v-if="cutList.length">
          <button v-for="c in cutList" :key="c.cut" type="button" @click="fireCut(c)">
            <span class="num">{{ c.cut }}</span> {{ c.title }}
          </button>
        </aside>
      </div>
    `,
  }).mount("#app");
}