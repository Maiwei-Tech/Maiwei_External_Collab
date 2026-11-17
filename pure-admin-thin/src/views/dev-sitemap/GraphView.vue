<script setup lang="ts">
/**
 * 「关系」页签 —— 页面组 → 后端模块 的分层依赖图。
 *
 * 它**不是列表的替代品**,分工写在 PROJECT_DOCUMENTATION.md:
 *   列表回答「它是什么 / 它有哪些 / 有没有错」,图只回答「它跟谁连 / 改它炸哪 / 哪里断了」。
 * 所以这一页刻意不追求全量:1061 个端点一个都不画成节点(变成边的粗细),
 * iframe / 外链页也不画(它们的接口调用在自己的 HTML 里,扫不到)。**折叠掉多少,页面上要写出来。**
 *
 * 渲染用 ECharts 6 的 series-graph + layout:'none' + 自算坐标(见 graph-model.ts)。
 * ⚠️ 三件套必须做齐(STYLE.md §4.4):暗色 MutationObserver / ResizeObserver / onUnmounted dispose。
 */
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import echarts from "@/plugins/echarts";
import type { ECharts } from "echarts/core";
import EmptyState from "@/components/portal/EmptyState.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import { scan, type PageEntry } from "./model";
import {
  buildGraph,
  edgeWidth,
  type GraphData,
  type GraphEdge,
  type GraphNode
} from "./graph-model";

const props = defineProps<{ pages: PageEntry[]; query: string }>();

const el = ref<HTMLElement | null>(null);
let chart: ECharts | null = null;
let resizeOb: ResizeObserver | null = null;
let themeOb: MutationObserver | null = null;

const data = computed<GraphData>(() => buildGraph(props.pages));
const picked = ref<
  { type: "node"; node: GraphNode } | { type: "edge"; edge: GraphEdge } | null
>(null);

/** 主题色、字体、字号从 CSS 变量实时读 —— 这样暗色切换只要重绘就跟上了,不用维护第二套色表 */
function tokens() {
  const s = getComputedStyle(document.documentElement);
  const v = (k: string) => s.getPropertyValue(k).trim();
  return {
    ink: v("--ink-strong"),
    body: v("--ink-body"),
    faint: v("--ink-faint"),
    ghost: v("--ink-ghost"),
    line: v("--line-strong"),
    panel: v("--surface-panel"),
    brand: v("--brand-600"),
    danger: v("--danger"),
    sans: v("--font-sans"),
    /** 节点标签是路径 / 模块名这类代码短码,12px 够用;tooltip 是要读的说明,13.5px */
    sizeLabel: parseFloat(v("--text-xs")),
    sizeReading: parseFloat(v("--text-reading"))
  };
}

const matches = (n: GraphNode) => {
  const q = props.query.trim().toLowerCase();
  return !!q && n.label.toLowerCase().includes(q);
};

function option() {
  const t = tokens();
  const g = data.value;
  const hit = props.query.trim() ? g.nodes.filter(matches).length : 0;

  return {
    backgroundColor: "transparent",
    animation: false, // >100 节点官方建议关布局动画
    tooltip: {
      confine: true,
      backgroundColor: t.panel,
      borderColor: t.line,
      borderWidth: 1,
      padding: [8, 12],
      textStyle: { color: t.body, fontFamily: t.sans, fontSize: t.sizeReading },
      // tooltip 是页面里的 DOM,圆角 / 投影 / 状态字色直接用 CSS 变量
      extraCssText:
        "border-radius: var(--radius-control); box-shadow: var(--studio-soft-shadow);",
      formatter: (p: any) =>
        p.dataType === "edge"
          ? `${p.data.sourceLabel} → ${p.data.targetLabel}<br/>${p.data.weight} 次接口调用` +
            (p.data.broken
              ? `<br/><b style="color: var(--danger-ink)">${p.data.broken} 条后端找不到</b>`
              : "")
          : `${p.data.title}<br/>${
              p.data.kind === "group"
                ? `${p.data.size} 个页面`
                : `${p.data.size} 个端点 · ${p.data.tables} 张表`
            }`
    },
    thumbnail: {
      show: g.nodes.length > 40,
      right: 8,
      bottom: 8,
      width: 120,
      height: 88,
      itemStyle: { color: "transparent", borderColor: t.line, borderWidth: 1 },
      windowStyle: {
        color: "transparent",
        borderColor: t.brand,
        borderWidth: 1
      }
    },
    series: [
      {
        type: "graph",
        layout: "none", // 没有分层布局可选,坐标是 graph-model.ts 自己算的
        roam: true,
        zoom: 0.9,
        // 给标签留边:ECharts 只按**节点坐标**算包围盒,标签是画在盒子外面的,
        // 不留边的话左列的 `/brand-generator` 这类长标签会被画布边缘切掉
        left: 96,
        right: 96,
        top: 24,
        bottom: 24,
        edgeSymbol: ["none", "arrow"],
        edgeSymbolSize: 6,
        // 标签必须避让:节点多的时候 ECharts 会把坐标压缩进容器,不避让就是一团糊字。
        // 宁可少显示几个标签(放大 / hover / 搜索都能看到),也不要叠字。
        labelLayout: { hideOverlap: true },
        label: {
          show: true,
          fontFamily: t.sans,
          fontSize: t.sizeLabel,
          color: t.body
        },
        emphasis: {
          focus: "adjacency",
          label: { color: t.ink, fontWeight: "bold" },
          lineStyle: { opacity: 0.95 }
        },
        blur: {
          itemStyle: { opacity: 0.18 },
          lineStyle: { opacity: 0.06 },
          label: { opacity: 0.2 }
        },
        categories: [
          { name: "页面组" },
          { name: "后端模块" },
          { name: "未被前端调用" }
        ],
        data: g.nodes.map(n => {
          const on = hit ? matches(n) : false;
          return {
            id: n.id,
            name: n.id,
            // ⚠️ 这个字段不能叫 label:下面 ECharts 自己的 `label:{…}` 配置会把它覆盖掉,
            //    tooltip 里就变成 [object Object](vue-tsc 的 TS1117 抓到的就是这个)
            title: n.label,
            kind: n.kind,
            size: n.size,
            tables: n.tables,
            x: n.x,
            y: n.y,
            value: n.size,
            category: n.kind === "group" ? 0 : n.orphan ? 2 : 1,
            symbol: n.kind === "group" ? "roundRect" : "rect",
            symbolSize:
              n.kind === "group"
                ? [Math.min(26, 10 + Math.sqrt(n.size) * 4), 14]
                : [Math.min(30, 10 + Math.sqrt(n.size) * 2.2), 14],
            itemStyle: {
              // 默认全中性灰,只有搜索命中才染品牌色 —— 全灰底上「有颜色」才是预注意信号
              color: on ? t.brand : n.orphan ? "transparent" : t.ghost,
              borderColor: on ? t.brand : n.orphan ? t.ghost : t.faint,
              borderWidth: 1,
              opacity: hit && !on ? 0.25 : 1
            },
            label: {
              show: true,
              position: n.kind === "group" ? "left" : "right",
              formatter: () => n.label,
              color: on ? t.brand : n.orphan ? t.faint : t.body,
              fontFamily: t.sans,
              fontSize: t.sizeLabel
            }
          };
        }),
        links: g.edges.map(e => ({
          source: e.source,
          target: e.target,
          sourceLabel: e.source.slice(2),
          targetLabel: e.target.slice(2),
          weight: e.weight,
          broken: e.broken,
          lineStyle: {
            width: edgeWidth(e.weight),
            // 边只做三态:常态 / 焦点 / 断链。不用颜色承载第四种信息
            color: e.broken ? t.danger : t.ghost,
            opacity: e.broken ? 0.9 : 0.45,
            curveness: 0.12
          }
        }))
      }
    ]
  };
}

function render() {
  if (!chart) return;
  chart.setOption(option() as any, { notMerge: true });
}

function init() {
  if (!el.value || chart) return;
  chart = echarts.init(el.value);
  chart.on("click", (p: any) => {
    if (p.dataType === "edge") {
      const e = data.value.edges.find(
        x => x.source === p.data.source && x.target === p.data.target
      );
      picked.value = e ? { type: "edge", edge: e } : null;
    } else if (p.dataType === "node") {
      const n = data.value.nodes.find(x => x.id === p.data.id);
      picked.value = n ? { type: "node", node: n } : null;
    }
  });
  render();

  if (typeof ResizeObserver !== "undefined" && !resizeOb) {
    resizeOb = new ResizeObserver(() => chart?.resize());
    resizeOb.observe(el.value);
  }
  if (!themeOb) {
    themeOb = new MutationObserver(ms => {
      ms.forEach(m => {
        if (m.attributeName === "class") render();
      });
    });
    themeOb.observe(document.documentElement, { attributes: true });
  }
}

onMounted(() => nextTick(init));
onUnmounted(() => {
  resizeOb?.disconnect();
  themeOb?.disconnect();
  chart?.dispose();
  chart = null;
});

watch(
  () => [props.pages, props.query],
  () => render(),
  { deep: false }
);

/** 选中模块时,把它的上游页面组与表摊出来 */
const detail = computed(() => {
  const p = picked.value;
  if (!p) return null;
  if (p.type === "edge") return null;
  const n = p.node;
  const ins = data.value.edges.filter(e => e.target === n.id);
  const outs = data.value.edges.filter(e => e.source === n.id);
  const router = scan.backend.routers.find(r => r.moduleDir === n.label);
  const row = router
    ? (scan.docs.rows.find(x => x.tokens.includes(router.var)) ??
      scan.docs.rows.find(x => x.prefix === router.prefix))
    : null;
  return {
    node: n,
    ins,
    outs,
    prefix: router?.prefix ?? "",
    duty: row?.duty ?? "",
    docs: row?.links ?? [],
    tables: scan.backend.tables
      .filter(t => t.module === n.label)
      .map(t => t.table)
  };
});
</script>

<template>
  <div class="gv">
    <p class="sm-note">
      左列是<b>页面组</b>、右列是<b>后端模块</b>，箭头方向是「谁调用谁」，线宽是调用的接口数（分三档，不是线性）。
      <b>刻意没画的</b>：{{ data.hidden.endpoints }}
      个接口端点（它们是边的粗细，点边看明细）、
      {{ data.hidden.tables }} 张表（选中模块后在右侧列出）、
      {{ data.hidden.pages }} 个不打接口或 iframe/外链的页面。断链的边是红色。
    </p>

    <EmptyState
      v-if="!data.nodes.length"
      icon="ph/tree-structure"
      title="没有可画的关系"
      description="构建期扫描没拿到页面与接口的对应关系"
    />

    <div v-else class="stage">
      <SectionCard flush>
        <div ref="el" class="canvas" />
      </SectionCard>

      <SectionCard class="side">
        <div class="side-body">
          <template v-if="!picked">
            <p class="hint">
              点一个节点看它的上下游，点一条边看这条边背后是哪些接口。
            </p>
            <dl class="legend">
              <div><span class="sw grp" />页面组（左）</div>
              <div><span class="sw mod" />后端模块（右）</div>
              <div><span class="sw orp" />未被门户前端调用</div>
              <div><span class="sw bad" />断链：前端调了后端没有</div>
            </dl>
          </template>

          <template v-else-if="picked.type === 'edge'">
            <h4 class="sh">
              {{ picked.edge.source.slice(2) }} →
              {{ picked.edge.target.slice(2) }}
            </h4>
            <p class="hint">
              {{ picked.edge.weight }} 次调用<span v-if="picked.edge.broken"
                >，其中 {{ picked.edge.broken }} 条后端找不到</span
              >
            </p>
            <ul class="calls">
              <li
                v-for="c in picked.edge.calls"
                :key="c.page + c.method + c.url"
              >
                <span class="m">{{ c.method }}</span>
                <span class="u" :class="{ bad: !c.matched }">{{ c.url }}</span>
                <span class="p">{{ c.page }}</span>
              </li>
            </ul>
          </template>

          <template v-else-if="detail">
            <h4 class="sh">{{ detail.node.label }}</h4>
            <p v-if="detail.prefix" class="mono dim">{{ detail.prefix }}</p>
            <p v-if="detail.duty" class="hint">{{ detail.duty }}</p>

            <template v-if="detail.node.kind === 'module'">
              <p class="hint">
                {{ detail.node.size }} 个端点 · {{ detail.tables.length }} 张表
              </p>
              <h5 class="sh2">被这些页面组调用 · {{ detail.ins.length }}</h5>
              <p v-if="!detail.ins.length" class="hint">
                门户前端没有调用它。不等于死代码 —— legacy
                HTML（/listing-app、/mwkj2-app、云仓
                H5）与外部系统也会打这些端点。
              </p>
              <ul v-else class="plain">
                <li v-for="e in detail.ins" :key="e.source" class="mono">
                  {{ e.source.slice(2) }}
                  <span class="dim">· {{ e.weight }} 次</span>
                </li>
              </ul>
              <h5 v-if="detail.tables.length" class="sh2">
                表 · {{ detail.tables.length }}
              </h5>
              <p v-if="detail.tables.length" class="mono dim">
                {{ detail.tables.join("、") }}
              </p>
              <h5 v-if="detail.docs.length" class="sh2">文档</h5>
              <p v-for="d in detail.docs" :key="d.href" class="mono dim">
                {{ d.href }}
              </p>
            </template>

            <template v-else>
              <p class="hint">{{ detail.node.size }} 个页面</p>
              <h5 class="sh2">调用这些模块 · {{ detail.outs.length }}</h5>
              <ul class="plain">
                <li v-for="e in detail.outs" :key="e.target" class="mono">
                  {{ e.target.slice(2) }}
                  <span class="dim">· {{ e.weight }} 次</span>
                </li>
              </ul>
            </template>
          </template>

          <button
            v-if="picked"
            type="button"
            class="back"
            @click="picked = null"
          >
            <IconifyIconOffline icon="ph/arrow-left" aria-hidden="true" />
            回到图例
          </button>
        </div>
      </SectionCard>
    </div>
  </div>
</template>

<style scoped lang="scss">
.sm-note {
  margin: 0 0 10px;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
}

/* 画布和右侧说明等高;说明太长就在卡片里自己滚 */
.stage {
  --stage-h: clamp(520px, calc(100vh - 300px), 1000px);

  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 16px;
  align-items: start;
}

.canvas {
  width: 100%;
  height: var(--stage-h);
}

.side {
  height: var(--stage-h);
}

.side :deep(.psc-body) {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}

.side-body {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hint {
  margin: 0;
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
}

.sh {
  margin: 0 0 2px;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.sh2 {
  margin: 12px 0 4px;
  font-size: var(--text-reading);
  font-weight: 600;
  color: var(--ink-strong);
}

.legend {
  margin: 10px 0 0;

  div {
    display: flex;
    gap: 8px;
    align-items: center;
    padding: 3px 0;
    font-size: var(--text-reading);
    color: var(--ink-body);
  }
}

/* 图例色块和图上的画法一一对应:组是圆角块、模块是方块、未调用是空心、断链是红线 */
.sw {
  flex: none;
  width: 16px;
  height: 10px;
  border: 1px solid var(--ink-faint);
  border-radius: var(--radius-sm);

  &.grp {
    background: var(--ink-ghost);
    border-radius: var(--radius-pill);
  }

  &.mod {
    background: var(--ink-ghost);
  }

  &.orp {
    background: transparent;
  }

  &.bad {
    height: 3px;
    background: var(--danger);
    border: 0;
  }
}

.calls,
.plain {
  padding: 0;
  margin: 6px 0 0;
  list-style: none;
}

.calls li {
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr);
  gap: 2px 6px;
  padding: 6px 0;

  & + li {
    border-top: 1px solid color-mix(in srgb, var(--line) 60%, transparent);
  }
}

.plain li {
  padding: 3px 0;
}

.m {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  line-height: 1.6;
  color: var(--ink-muted);
}

.u {
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-body);
  overflow-wrap: anywhere;

  &.bad {
    color: var(--danger-ink);
  }
}

.p {
  grid-column: 2;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.mono {
  margin: 0;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-body);
  overflow-wrap: anywhere;
}

.dim {
  color: var(--ink-muted);
}

.back {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  align-self: flex-start;
  padding: 2px 0;
  margin-top: 12px;
  font-family: var(--font-sans);
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--brand-ink);
  cursor: pointer;
  background: none;
  border: 0;

  &:hover {
    text-decoration: underline;
    text-underline-offset: 3px;
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

@media (width <= 900px) {
  .stage {
    grid-template-columns: minmax(0, 1fr);
  }

  .canvas {
    height: 420px;
  }

  .side {
    height: auto;
  }
}
</style>
