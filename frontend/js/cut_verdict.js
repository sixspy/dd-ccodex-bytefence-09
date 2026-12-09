// 切口裁决面板：把 POST /api/fence/codec/* 的结构化结局渲染到「字典越界面」。
// 切口 9 为当班甲路径（越界硬阻断），其余切口仍是空桩回包，做通用展示。
export const CutVerdictPanel = {
  props: {
    verdict: { type: Object, default: null },
  },
  computed: {
    tone() {
      const v = this.verdict;
      if (!v) return "";
      if (v.cut === 9 && v.outcome === "blocked") return "is-blocked";
      if (v.cut === 9 && v.outcome === "clean") return "is-clean";
      if (v.pending) return "is-pending";
      return v.blocked ? "is-blocked" : "is-clean";
    },
    badgeText() {
      const v = this.verdict;
      if (!v) return "";
      if (v.cut === 9 && v.outcome === "blocked") return "越界拦截 · 解析停住";
      if (v.cut === 9 && v.outcome === "clean") return "引用在表内 · 未触发";
      if (v.pending) return "空桩待写";
      return v.blocked ? "已拦截" : "已裁决";
    },
    surfaceEntries() {
      const surfaces = (this.verdict && this.verdict.surfaces) || {};
      const labels = {
        dict_boundary: "字典越界面",
        official_registry: "正式记录册",
        isolate_desk: "隔离草稿台",
        completeness_board: "齐套看板",
      };
      return Object.entries(surfaces).map(([key, value]) => ({
        key,
        label: labels[key] || key,
        value: String(value),
      }));
    },
    knownIdsText() {
      const ids = (this.verdict && this.verdict.known_ids) || [];
      return ids.length ? ids.join(", ") : "—";
    },
  },
  methods: {
    surfaceTone(value) {
      if (/zero_add|blocked_at_ref|not_green/.test(value)) return "cv-good";
      if (/unchanged|in_table|budget_gate/.test(value)) return "cv-ok";
      return "cv-muted";
    },
  },
  template: `
    <section v-if="verdict" class="cut-verdict" :class="tone" aria-live="polite">
      <header class="cv-head">
        <span class="cv-badge">{{ badgeText }}</span>
        <h3>{{ verdict.title || '切口裁决' }}<span class="cv-cut-no">#{{ verdict.cut }}</span></h3>
        <span class="cv-lane" v-if="verdict.lane_label">{{ verdict.lane_label }}</span>
      </header>

      <div v-if="verdict.cut === 9 && verdict.outcome === 'blocked'" class="cv-body">
        <p class="cv-message">{{ verdict.message || verdict.detail }}</p>
        <dl class="cv-facts">
          <div><dt>字典引用编号</dt><dd class="num cv-ref">{{ verdict.ref_id }}</dd></div>
          <div><dt>字典表长（表项数）</dt><dd class="num">{{ verdict.table_len }}</dd></div>
          <div><dt>表内已有编号</dt><dd class="num">[{{ knownIdsText }}]</dd></div>
          <div><dt>解析结局</dt><dd class="cv-stop">立即停住</dd></div>
          <div><dt>正式记录册</dt><dd class="cv-zero">零增（本席现 {{ verdict.official_count }} 条）</dd></div>
          <div><dt>隔离草稿</dt><dd class="num">#{{ verdict.isolated_id }}</dd></div>
          <div><dt>齐套看板</dt><dd class="cv-red">越界批次不亮绿</dd></div>
        </dl>
        <ul class="cv-surfaces">
          <li v-for="item in surfaceEntries" :key="item.key">
            <span class="cv-surface-label">{{ item.label }}</span>
            <span :class="['cv-surface-value', surfaceTone(item.value)]">{{ item.value }}</span>
          </li>
        </ul>
      </div>

      <div v-else-if="verdict.cut === 9 && verdict.outcome === 'clean'" class="cv-body">
        <p class="cv-message">{{ verdict.message || verdict.detail }}</p>
        <dl class="cv-facts">
          <div><dt>容器版本</dt><dd class="num">{{ verdict.version }}</dd></div>
          <div><dt>字典项</dt><dd class="num">{{ verdict.dict_size }}</dd></div>
          <div><dt>提取记录</dt><dd class="num">{{ verdict.record_count }}</dd></div>
          <div><dt>本席正式册</dt><dd class="num">{{ verdict.official_count }} 条</dd></div>
        </dl>
      </div>

      <p v-else class="cv-message">{{ verdict.detail || verdict.message || "切口已响应" }}</p>
    </section>
  `,
};
