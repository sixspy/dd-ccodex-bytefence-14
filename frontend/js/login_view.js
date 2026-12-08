import { request } from "./api.js";

export const LoginPanel = {
  emits: ["enter"],
  data() {
    return {
      username: "fence01",
      password: "fence01",
      error: "",
      busy: false,
    };
  },
  methods: {
    async submit() {
      this.busy = true;
      this.error = "";
      try {
        const profile = await request("/api/fence/session/enter", {
          method: "POST",
          body: { username: this.username, password: this.password },
        });
        this.$emit("enter", profile);
      } catch (err) {
        this.error = err.message;
      } finally {
        this.busy = false;
      }
    },
  },
  template: `
    <section class="login-stage">
      <div class="fence-frame">
        <p class="eyebrow">BF02 对抗台</p>
        <h1>畸形字节流对抗编解码台</h1>
        <p class="tower-copy">投喂十六进制或 Base64 样本，解码预览后写入正式记录册；畸形块只进隔离草稿。</p>
        <form @submit.prevent="submit">
          <label><span>工号</span><input v-model="username" autocomplete="username" /></label>
          <label><span>口令</span><input v-model="password" type="password" autocomplete="current-password" /></label>
          <p class="login-error" v-if="error">{{ error }}</p>
          <button class="wide" type="submit" :disabled="busy">进入编解码台</button>
        </form>
      </div>
    </section>
  `,
};