import { bytesText, flagChip, kbText, msText } from "./format.js";

const BLOCKER_LABEL = {
  snapshot_green_flag_off: "快照绿旗未置",
  decode_heap_over_budget: "解码堆越预算",
  peak_heap_over_budget: "尖峰堆越预算",
  ttfb_over_budget: "首包延迟超标",
  dict_ref_oob_batch: "最近批次含字典引用越界",
  rejected_batch: "最近批次存在拒收",
};

export const StabilityBoard = {
  props: {
    snapshot: { type: Object, default: null },
  },
  computed: {
    flags() {
      return (this.snapshot && this.snapshot.budget) || {};
    },
    blockerText() {
      const blockers = (this.snapshot && this.snapshot.green_blockers) || [];
      if (!blockers.length) return "";
      return blockers.map((b) => BLOCKER_LABEL[b] || b).join("；");
    },
    oobActive() {
      return Boolean(this.snapshot && (this.snapshot.dict_oob_total > 0 ||
        (this.snapshot.green_blockers || []).includes("dict_ref_oob_batch")));
    },
  },
  methods: { bytesText, kbText, msText, flagChip },
  template: `
    <section class="desk-panel">
      <header class="panel-head">
        <h2>内存与稳定看板</h2>
        <p>解码堆、尖峰与首包延迟；齐套绿须与堆占用、拒收/越界同屏核对。</p>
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
          <p class="big" :class="{ 'oob-note': !snapshot.budget_green }">{{ snapshot.budget_green ? '已亮' : '未亮' }}</p>
          <p>稳定分 {{ snapshot.stability }}</p>
          <p v-if="blockerText" class="oob-note">不放行：{{ blockerText }}</p>
        </div>
        <p class="wide-note" :class="['oob-note', { 'is-clear': !oobActive }]">
          字典引用越界累计 {{ snapshot.dict_oob_total || 0 }}
          （拒收行 {{ snapshot.dict_oob_rejects || 0 }} · 隔离草稿 {{ snapshot.dict_oob_drafts || 0 }}）
          · 最近批次：{{ snapshot.last_batch_outcome || '—' }}
        </p>
        <p class="wide-note muted">
          进程 RSS {{ kbText(snapshot.process_rss_kb) }} / 内存线 {{ kbText(snapshot.rss_limit_kb) }}
          · 进程内存{{ snapshot.memory_ok ? '在限内' : '越线' }}
        </p>
        <p class="wide-note">已解码样本 {{ snapshot.samples_decoded }} · 拒收 {{ snapshot.rejects_count }} · 载荷 {{ bytesText(snapshot.payload_bytes) }}</p>
        <p class="wide-note muted">{{ snapshot.notes }}</p>
      </div>
      <p v-else class="muted">尚无快照</p>
    </section>
  `,
};
