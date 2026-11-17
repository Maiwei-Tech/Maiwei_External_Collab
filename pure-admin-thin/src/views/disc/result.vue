<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, nextTick } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import {
  discApi,
  loadSession,
  clearSession,
  type ResultResp
} from "@/api/disc";
import {
  DISC_TYPES,
  DISC_ORDER,
  typeShortLabel,
  type DiscCode
} from "./interpretation";

defineOptions({ name: "DiscResult" });

const route = useRoute();
const router = useRouter();
const attemptId = Number(route.params.id);

const loading = ref(true);
const data = ref<ResultResp | null>(null);
const revealed = ref(false);

const chartEl = ref<HTMLDivElement | null>(null);
let chart: ECharts | null = null;
let resizeOb: ResizeObserver | null = null;

const primary = computed<DiscCode | null>(
  () => (data.value?.primary as DiscCode) ?? null
);
const secondary = computed<DiscCode | null>(
  () => (data.value?.secondary as DiscCode) ?? null
);

// 4 维按分数降序
const ranked = computed(() => {
  const s = data.value?.scores;
  if (!s) return [];
  return [...DISC_ORDER]
    .map(code => ({ code, value: s[code], meta: DISC_TYPES[code] }))
    .sort((a, b) => b.value - a.value);
});

// 雷达坐标轴按实际分数区间自适应放大(纯展示,四维共用同一 min/max;真实分见右侧条形)
const axisRange = computed(() => {
  const s = data.value?.scores;
  if (!s) return { min: 0, max: 100 };
  const vals = [s.D, s.I, s.S, s.C];
  const lo = Math.min(...vals);
  const hi = Math.max(...vals);
  const pad = Math.max(5, Math.round((hi - lo) * 0.4));
  let min = Math.max(0, lo - pad);
  let max = Math.min(100, hi + pad);
  if (max - min < 20) {
    // 剖面很平时给个最小可视跨度,避免缩成一个点
    const mid = (min + max) / 2;
    min = Math.max(0, Math.round(mid - 10));
    max = Math.min(100, Math.round(mid + 10));
  }
  return { min, max };
});

// 条形长度按自适应区间放大(与雷达同一区间);右侧数字仍是真实 0–100 分
function barPct(v: number): number {
  const { min, max } = axisRange.value;
  if (max <= min) return 0;
  return Math.round(((v - min) / (max - min)) * 100);
}

onMounted(async () => {
  const sess = loadSession();
  if (!sess) {
    ElMessage.error("找不到测评会话，无法查看结果");
    setTimeout(() => router.push("/disc/start"), 1000);
    return;
  }
  try {
    const res = await discApi.result(attemptId, sess.token);
    if (res.status === "in_progress") {
      router.push(`/disc/take/${attemptId}`);
      return;
    }
    data.value = res;
    await nextTick();
    initChart();
    setTimeout(() => (revealed.value = true), 60);
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || "加载结果失败");
  } finally {
    loading.value = false;
  }
});

onBeforeUnmount(() => {
  resizeOb?.disconnect();
  chart?.dispose();
  chart = null;
});

function initChart() {
  if (!chartEl.value || !data.value) return;
  chart = echarts.init(chartEl.value);
  const s = data.value.scores;
  const r = axisRange.value;
  chart.setOption({
    radar: {
      shape: "polygon",
      radius: "66%",
      center: ["50%", "54%"],
      indicator: [
        { name: "D 支配", min: r.min, max: r.max },
        { name: "I 影响", min: r.min, max: r.max },
        { name: "S 稳健", min: r.min, max: r.max },
        { name: "C 谨慎", min: r.min, max: r.max }
      ],
      axisName: { color: "#3f3f46", fontSize: 13, fontWeight: 500 },
      splitLine: { lineStyle: { color: "#e7eaef" } },
      splitArea: { areaStyle: { color: ["#ffffff", "#fafbfc"] } },
      axisLine: { lineStyle: { color: "#e7eaef" } }
    },
    series: [
      {
        type: "radar",
        symbolSize: 6,
        data: [
          {
            value: [s.D, s.I, s.S, s.C],
            name: "你的画像",
            areaStyle: { color: "rgba(2,78,186,0.14)" },
            lineStyle: { color: "#024eba", width: 2 },
            itemStyle: { color: "#024eba" }
          }
        ],
        animationDuration: 950,
        animationEasing: "cubicOut"
      }
    ]
  });
  resizeOb = new ResizeObserver(() => chart?.resize());
  resizeOb.observe(chartEl.value);
}

function restart() {
  clearSession();
  router.push("/disc/start");
}
function doPrint() {
  window.print();
}
</script>

<template>
  <div v-loading="loading" class="disc-result">
    <div class="bg-grid" aria-hidden="true" />

    <main v-if="data" class="dr-wrap">
      <!-- 头 -->
      <header class="dr-head">
        <div class="dr-eyebrow mono">DISC · 你的行为风格画像</div>
        <h1 class="dr-title">{{ data.candidate_name }} 的 DISC 画像</h1>
        <div v-if="primary" class="dr-primary">
          <span
            class="dp-badge"
            :style="{ background: DISC_TYPES[primary].color }"
            >{{ DISC_TYPES[primary].animalCn }}</span
          >
          <span class="dp-name">{{ DISC_TYPES[primary].name }}</span>
          <span v-if="secondary" class="dp-plus mono"
            >＋ {{ DISC_TYPES[secondary].short }}</span
          >
        </div>
      </header>

      <!-- 雷达 + 四维条 -->
      <section class="dr-grid">
        <div class="dr-chart-card">
          <div ref="chartEl" class="dr-chart" />
          <div class="dr-chart-note mono">
            轴 {{ axisRange.min }}–{{ axisRange.max }} ·
            已放大以看清差异（真实分见右侧 0–100）
          </div>
        </div>
        <div class="dr-bars-card">
          <div class="bars-eyebrow mono">SCORES · 四维得分（0–100）</div>
          <div
            v-for="row in ranked"
            :key="row.code"
            class="bar-row"
            :class="{ top: row.code === primary }"
          >
            <div class="br-lab">
              <span class="br-dot" :style="{ background: row.meta.color }" />
              {{ typeShortLabel(row.code) }}
            </div>
            <div class="br-track">
              <i
                class="br-fill"
                :style="{
                  width: (revealed ? barPct(row.value) : 0) + '%',
                  background: row.meta.color
                }"
              />
            </div>
            <div class="br-val mono">{{ row.value }}</div>
          </div>
          <p class="bars-note">
            右侧数字是真实分（0–100，每组「最像 /
            最不像」归一化而来）；条形长度已按你的分数区间放大，只为看清四维差异。
          </p>
        </div>
      </section>

      <!-- 主型解读 -->
      <section
        v-if="primary"
        class="type-card"
        :style="{ '--tc': DISC_TYPES[primary].color }"
      >
        <h3 class="tc-title">
          <span
            class="tc-badge"
            :style="{ background: DISC_TYPES[primary].color }"
            >{{ DISC_TYPES[primary].animal }}</span
          >
          {{ DISC_TYPES[primary].name }}
        </h3>
        <p class="tc-axis">{{ DISC_TYPES[primary].axis }}</p>
        <div class="tc-grid">
          <div>
            <h4>核心特征</h4>
            <ul>
              <li v-for="(k, i) in DISC_TYPES[primary].keys" :key="i">
                {{ k }}
              </li>
            </ul>
            <h4 class="mt">优势</h4>
            <ul>
              <li v-for="(k, i) in DISC_TYPES[primary].plus" :key="i">
                {{ k }}
              </li>
            </ul>
          </div>
          <div>
            <h4>容易踩的坑</h4>
            <ul>
              <li v-for="(k, i) in DISC_TYPES[primary].minus" :key="i">
                {{ k }}
              </li>
            </ul>
            <h4 class="mt">驱动 / 担心</h4>
            <ul>
              <li>看重：{{ DISC_TYPES[primary].drive }}</li>
              <li>担心：{{ DISC_TYPES[primary].fear }}</li>
            </ul>
          </div>
        </div>
        <div class="tc-foot">
          <div>
            <span class="tcf-lab mono">如何与这类人沟通</span
            >{{ DISC_TYPES[primary].talk }}
          </div>
          <div>
            <span class="tcf-lab mono">常见适配岗位</span
            >{{ DISC_TYPES[primary].jobs }}
          </div>
        </div>
      </section>

      <!-- 次型(混合型) -->
      <section
        v-if="secondary"
        class="type-card sec"
        :style="{ '--tc': DISC_TYPES[secondary].color }"
      >
        <h3 class="tc-title">
          <span
            class="tc-badge"
            :style="{ background: DISC_TYPES[secondary].color }"
            >{{ DISC_TYPES[secondary].animal }}</span
          >
          次主导：{{ DISC_TYPES[secondary].name }}
        </h3>
        <p class="tc-axis">{{ DISC_TYPES[secondary].axis }}</p>
        <div class="tc-grid">
          <div>
            <h4>核心 / 优势</h4>
            <ul>
              <li
                v-for="(k, i) in DISC_TYPES[secondary].keys.concat(
                  DISC_TYPES[secondary].plus
                )"
                :key="i"
              >
                {{ k }}
              </li>
            </ul>
          </div>
          <div>
            <h4>容易踩的坑</h4>
            <ul>
              <li v-for="(k, i) in DISC_TYPES[secondary].minus" :key="i">
                {{ k }}
              </li>
            </ul>
          </div>
        </div>
      </section>

      <div class="dr-mix">
        <b>怎么读这份画像？</b>
        大多数人不是「纯粹的一种」，而是<b>混合型</b>（如 DI / SC / DC…）。
        四项越接近越均衡、适应性越强；某项一骑绝尘则该风格越鲜明。DISC
        描述的是<b>行为偏好</b>，
        会随场合变化——它帮你更懂自己怎么和别人协作，而不是给你贴一个标签。
      </div>

      <div class="dr-actions">
        <button class="btn-ghost" @click="doPrint">打印 / 存 PDF</button>
        <button class="btn-solid" @click="restart">重新测评</button>
      </div>

      <footer class="dr-foot mono">
        © MAIWEI TECH · DISC ASSESSMENT · 2026
      </footer>
    </main>
  </div>
</template>

<style scoped lang="scss">
.disc-result {
  min-height: 100vh;
  background: #fafaf5;
  font-family: var(--font-sans, "Inter", "PingFang SC", sans-serif);
  position: relative;
  isolation: isolate;
  padding: 48px 24px 96px;
}
.mono {
  font-family: var(--font-mono, "JetBrains Mono", "Menlo", monospace);
  font-feature-settings:
    "tnum" 1,
    "lnum" 1;
}
.bg-grid {
  position: fixed;
  inset: 0;
  background-image:
    linear-gradient(rgb(2 78 186 / 0.04) 1px, transparent 1px),
    linear-gradient(90deg, rgb(2 78 186 / 0.04) 1px, transparent 1px);
  background-size: 64px 64px;
  mask-image: radial-gradient(
    ellipse 80% 50% at 50% 18%,
    #000 40%,
    transparent 100%
  );
  pointer-events: none;
  z-index: -1;
}
.dr-wrap {
  max-width: 880px;
  margin: 0 auto;
}

/* 头 */
.dr-head {
  margin-bottom: 22px;
}
.dr-eyebrow {
  font-size: 12px;
  letter-spacing: 0.24em;
  font-weight: 500;
  color: #024eba;
  margin-bottom: 12px;
}
.dr-title {
  font-size: 32px;
  font-weight: 600;
  letter-spacing: -0.02em;
  margin: 0 0 14px;
  color: #18181b;
}
.dr-primary {
  display: flex;
  align-items: center;
  gap: 12px;
}
.dp-badge {
  font-family: var(--font-mono);
  font-size: 13px;
  color: #fff;
  padding: 4px 12px;
  border-radius: 999px;
  font-weight: 600;
}
.dp-name {
  font-size: 19px;
  font-weight: 600;
  color: #18181b;
}
.dp-plus {
  font-size: 14px;
  color: #71717a;
}

/* 雷达 + 四维条 */
.dr-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
  margin-bottom: 18px;
}
.dr-chart-card,
.dr-bars-card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 18px 20px;
}
.dr-chart {
  width: 100%;
  height: 320px;
}
.dr-chart-note {
  margin-top: 6px;
  text-align: center;
  font-size: 10.5px;
  letter-spacing: 0.02em;
  color: #a1a1aa;
}
.bars-eyebrow {
  font-size: 10.5px;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: #a1a1aa;
  font-weight: 600;
  margin-bottom: 16px;
}
.bar-row {
  display: grid;
  grid-template-columns: 120px 1fr 36px;
  align-items: center;
  gap: 10px;
  margin: 12px 0;
}
.br-lab {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 500;
  color: #3f3f46;
}
.bar-row.top .br-lab {
  font-weight: 700;
  color: #18181b;
}
.br-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex-shrink: 0;
}
.br-track {
  height: 22px;
  background: #f1f3f6;
  border-radius: 6px;
  overflow: hidden;
}
.br-fill {
  display: block;
  height: 100%;
  border-radius: 6px;
  transition: width 0.9s cubic-bezier(0.2, 0.7, 0.2, 1);
}
.br-val {
  font-size: 14px;
  font-weight: 600;
  text-align: right;
  color: #3f3f46;
}
.bars-note {
  margin: 14px 0 0;
  font-size: 12px;
  line-height: 1.7;
  color: #a1a1aa;
}

/* 类型卡 */
.type-card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-left: 4px solid var(--tc);
  border-radius: 12px;
  padding: 24px 26px;
  margin-bottom: 16px;
}
.type-card.sec {
  background: #fcfcfb;
}
.tc-title {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 0 0 4px;
  font-size: 20px;
  font-weight: 600;
  color: #18181b;
}
.tc-badge {
  font-family: var(--font-mono);
  font-size: 12px;
  color: #fff;
  padding: 3px 10px;
  border-radius: 999px;
  font-weight: 600;
}
.tc-axis {
  font-size: 13px;
  color: #71717a;
  margin: 0 0 16px;
}
.tc-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
}
.tc-grid h4 {
  font-family: var(--font-mono);
  font-size: 11px;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: #a1a1aa;
  margin: 0 0 8px;
  &.mt {
    margin-top: 16px;
  }
}
.tc-grid ul {
  margin: 0;
  padding-left: 18px;
  font-size: 14px;
  line-height: 1.75;
  color: #3f3f46;
}
.tc-grid li {
  margin: 3px 0;
}
.tc-foot {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid #f0f0f0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  font-size: 14px;
  line-height: 1.75;
  color: #3f3f46;
}
.tcf-lab {
  display: block;
  font-size: 10.5px;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: #a1a1aa;
  margin-bottom: 4px;
}

.dr-mix {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 18px 22px;
  font-size: 14px;
  line-height: 1.85;
  color: #3f3f46;
  b {
    color: #18181b;
  }
}

.dr-actions {
  display: flex;
  justify-content: center;
  gap: 14px;
  margin: 28px 0 0;
}
.btn-ghost,
.btn-solid {
  padding: 12px 28px;
  border-radius: 8px;
  font-size: 14.5px;
  font-weight: 500;
  cursor: pointer;
  font-family: inherit;
  transition: all 0.15s;
}
.btn-ghost {
  background: #fff;
  border: 1px solid #d4d4d8;
  color: #18181b;
  &:hover {
    border-color: #024eba;
    color: #024eba;
  }
}
.btn-solid {
  background: #024eba;
  border: 1px solid #013a8c;
  color: #fff;
  &:hover {
    background: #013a8c;
  }
}
.dr-foot {
  margin-top: 36px;
  text-align: center;
  font-size: 9px;
  letter-spacing: 0.24em;
  color: #d4d4d8;
}

@media (max-width: 760px) {
  .dr-grid {
    grid-template-columns: 1fr;
  }
  .tc-grid {
    grid-template-columns: 1fr;
  }
  .bar-row {
    grid-template-columns: 104px 1fr 32px;
  }
}
@media print {
  .bg-grid,
  .dr-actions {
    display: none;
  }
  .disc-result {
    background: #fff;
  }
}
</style>
