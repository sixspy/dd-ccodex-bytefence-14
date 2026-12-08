export const PendingStrip = {
  props: {
    text: { type: String, default: "" },
    cuts: { type: Array, default: () => [] },
  },
  template: `
    <aside class="pending-strip" v-if="text || cuts.length">
      <p class="pending-line" v-if="text">{{ text }}</p>
      <ul class="cut-mini" v-if="cuts.length">
        <li v-for="item in cuts.slice(0, 6)" :key="item.cut">
          <span class="num">{{ item.cut }}</span> {{ item.title }}
        </li>
      </ul>
    </aside>
  `,
};