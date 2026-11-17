<script setup lang="ts">
/**
 * 一个 SKU(或组合品的一个子件)的快递单:每单一段,「状态 + 快递公司 + 单号 + 哪张采购单」,
 * 下面是最新一条轨迹原文;「全部轨迹」原地展开整串。在结果表的展开行里用。
 *
 * 原文是快递公司给的,里面有快递员电话、签收人 —— 用户 2026-09-30 定了原样显示(同「采购追踪」)。
 * 只用文本插值,不拼 HTML。
 */
import { reactive } from "vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import type { StockShipment } from "@/api/stock-check";

defineOptions({ name: "StockShipmentList" });

defineProps<{ shipments: StockShipment[] }>();

const STATUS = {
  signed: { tone: "success", label: "已签收" },
  shipping: { tone: "brand", label: "运输中" },
  unavailable: { tone: "warning", label: "物流不明" }
} as const;

const trailOpen = reactive<Record<string, boolean>>({});

function status(s: StockShipment) {
  return STATUS[s.status] ?? STATUS.unavailable;
}

function key(s: StockShipment): string {
  return `${s.order_sn}/${s.number}`;
}

/** 2026-09-26T09:48:29+08:00 → 9/26 09:48 */
function stamp(iso: string): string {
  const m = /^\d{4}-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso || "");
  return m ? `${Number(m[1])}/${Number(m[2])} ${m[3]}:${m[4]}` : "";
}

function orderText(s: StockShipment): string {
  const split = s.parcels > 1 ? `（分 ${s.parcels} 个快递单）` : "";
  return `采购单 ${s.order_sn} · ${s.qty} ${s.unit || "件"}${split}`;
}

/** 没有轨迹原文时写什么:查不到的写原因;签收了但这次没拿到原文(补原文那次没查成)写签收日 */
function fallback(s: StockShipment): string {
  if (s.status === "unavailable") {
    return s.detail ? `查不到轨迹：${s.detail}` : "查不到轨迹";
  }
  const m = /^\d{4}-(\d{2})-(\d{2})/.exec(s.signed_at || "");
  return m
    ? `${Number(m[1])}/${Number(m[2])} 签收，这次没取到轨迹原文`
    : "这次没取到轨迹原文";
}
</script>

<template>
  <div class="ssl">
    <div v-for="s in shipments" :key="key(s)" class="ssl-item">
      <div class="ssl-head">
        <StatusBadge :tone="status(s).tone">{{ status(s).label }}</StatusBadge>
        <span class="ssl-company">{{ s.company || "快递公司未知" }}</span>
        <span class="ssl-number">{{ s.number }}</span>
        <span class="ssl-order">{{ orderText(s) }}</span>
        <span v-if="s.carrier" class="ssl-order">查询编码 {{ s.carrier }}</span>
        <span v-if="s.queried_at" class="ssl-order"
          >查询 {{ stamp(s.queried_at) }}</span
        >
      </div>
      <div class="ssl-line">
        <span class="ssl-time">{{
          s.events.length ? stamp(s.events[0].time) : ""
        }}</span>
        <span v-if="s.events.length" class="ssl-text">{{
          s.events[0].desc
        }}</span>
        <span v-else class="ssl-text is-muted">{{ fallback(s) }}</span>
      </div>
      <div
        v-if="s.detail && (s.status !== 'unavailable' || s.events.length)"
        class="ssl-diagnostic"
      >
        {{ s.detail }}
      </div>
      <button
        v-if="s.events.length > 1"
        type="button"
        class="ssl-more"
        :aria-expanded="!!trailOpen[key(s)]"
        @click="trailOpen[key(s)] = !trailOpen[key(s)]"
      >
        {{
          trailOpen[key(s)] ? "收起轨迹" : `全部轨迹（${s.events.length} 条）`
        }}
      </button>
      <ol v-if="trailOpen[key(s)]" class="ssl-trail">
        <li v-for="(e, i) in s.events" :key="i">
          <span class="ssl-time">{{ stamp(e.time) }}</span>
          <span>{{ e.desc }}</span>
        </li>
      </ol>
    </div>
  </div>
</template>

<style scoped lang="scss">
/* 时间列宽:放得下「12/31 23:59」;原文和「全部轨迹」都对齐到时间列右边 */
.ssl {
  --ssl-time: 88px;
  --ssl-gap: 12px;

  display: flex;
  flex-direction: column;
  padding: 2px 16px 6px 36px;
}

.ssl-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 0;
  font-size: var(--text-reading);
  border-bottom: 1px solid color-mix(in srgb, var(--line) 80%, transparent);

  &:last-child {
    border-bottom: 0;
  }
}

.ssl-head {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  align-items: center;
}

.ssl-company {
  font-weight: 600;
  color: var(--ink-strong);
}

.ssl-number {
  font-family: var(--font-mono);
  color: var(--ink-strong);
  user-select: all;
}

.ssl-order {
  font-variant-numeric: tabular-nums;
  color: var(--ink-muted);
}

.ssl-line,
.ssl-trail li {
  display: grid;
  grid-template-columns: var(--ssl-time) minmax(0, 1fr);
  gap: var(--ssl-gap);
  align-items: baseline;
}

.ssl-time {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
  color: var(--ink-faint);
  white-space: nowrap;
}

.ssl-text {
  max-width: 84ch;
  color: var(--ink-body);

  &.is-muted {
    color: var(--ink-muted);
  }
}

.ssl-diagnostic {
  color: var(--warning-ink);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}

.ssl-more {
  align-self: flex-start;
  padding: 2px 8px;

  /* 按钮自带左内边距,往回让一点,字和原文左边对齐 */
  margin-left: calc(var(--ssl-time) + var(--ssl-gap) - 8px);
  font-size: var(--text-sm);
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-md);
  transition:
    color var(--motion-fast) var(--ease-out),
    background var(--motion-fast) var(--ease-out);

  &:hover {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }
}

.ssl-trail {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 0 0 0 16px;
  margin: 2px 0 0 calc(var(--ssl-time) + var(--ssl-gap));
  color: var(--ink-muted);
  list-style: none;
  border-left: 1px solid var(--line-strong);

  li {
    position: relative;
  }

  /* 轴上的点:最新那条实心 */
  li::before {
    position: absolute;
    top: 7px;
    left: -20px;
    width: 7px;
    height: 7px;
    content: "";
    background: var(--surface-sunken);
    border-radius: 50%;
    box-shadow: 0 0 0 1px var(--ink-faint);
  }

  li:first-child::before {
    background: var(--ink-muted);
  }
}

@media (width <= 720px) {
  .ssl {
    padding-left: 16px;
  }

  .ssl-line,
  .ssl-trail li {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }

  .ssl-more,
  .ssl-trail {
    margin-left: 0;
  }
}
</style>
