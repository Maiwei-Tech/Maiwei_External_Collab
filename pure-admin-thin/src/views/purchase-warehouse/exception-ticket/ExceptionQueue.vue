<script setup lang="ts">
/**
 * 异常队列(左栏)—— 「队列 + 决策票据」形态的队列半边(STYLE.md §4.3,设计 2026-09-17 §4.1)。
 *
 * 只负责三件事:按状态分段、筛选(仓库操作台视图才有)、选中一行。数据由容器给,不自己拉。
 * 段名说的是「这单现在停在谁手上」;决策人那一侧把「待决策」叫成「待我决定」—— 主语是他。
 */
import { computed, ref } from "vue";
import type { ExceptionBrief } from "@/api/warehouse-exception";
import { segmentsFor } from "./segments";

defineOptions({ name: "ExceptionQueue" });

const props = defineProps<{
  records: ExceptionBrief[];
  selectedId: number | null;
  /** all = 仓库操作台 / admin(全量,可筛);mine = 决策人(只有指派给我的) */
  scope: "all" | "mine";
  segment: string;
  loading: boolean;
}>();
const emit = defineEmits<{
  (e: "select", id: number): void;
  (e: "update:segment", value: string): void;
  (
    e: "search",
    p: {
      sku: string;
      order_sn: string;
      reporter: string;
      pending_return: boolean;
    }
  ): void;
}>();

const segments = computed(() => segmentsFor(props.scope));
/* 段头的数字数的是**这次拉回来的全部**(后端一次给 ≤500 条、不分页),
   与旧页那 4 张 KPI 卡是同一个数 —— 但摆在段头就不会被误读成全局统计。 */
const counts = computed(() => {
  const c: Record<string, number> = {};
  for (const s of segments.value)
    c[s.key] = props.records.filter(r => s.statuses.includes(r.status)).length;
  return c;
});
const rows = computed(() => {
  const seg = segments.value.find(s => s.key === props.segment);
  return seg ? props.records.filter(r => seg.statuses.includes(r.status)) : [];
});

const sku = ref("");
const orderSn = ref("");
const reporter = ref("");
const pendingReturn = ref(false);
function fire() {
  emit("search", {
    sku: sku.value.trim(),
    order_sn: orderSn.value.trim(),
    reporter: reporter.value.trim(),
    pending_return: pendingReturn.value
  });
}
function togglePending() {
  pendingReturn.value = !pendingReturn.value;
  fire();
}

function tone(s: string) {
  if (s === "已关闭") return "done";
  if (s === "待关闭复核") return "review";
  if (s === "待决策") return "todo";
  return "doing";
}
function fmtTime(t: string | null) {
  return t ? t.replace("T", " ").slice(5, 16) : "—";
}
function ownerLabel(r: ExceptionBrief) {
  const role =
    r.owner_role === "ops"
      ? "运营"
      : r.owner_role === "purchase"
        ? "采购"
        : r.owner_role === "qc"
          ? "质检"
          : "";
  return [role, r.owner_name].filter(Boolean).join(" · ") || "未指派";
}
</script>

<template>
  <section class="xq" aria-label="异常队列">
    <div class="xq-seg" role="tablist">
      <button
        v-for="s in segments"
        :key="s.key"
        type="button"
        role="tab"
        class="xq-tab"
        :class="{ on: segment === s.key }"
        :aria-selected="segment === s.key"
        @click="emit('update:segment', s.key)"
      >
        {{ s.label
        }}<span v-if="counts[s.key]" class="n mono">{{ counts[s.key] }}</span>
      </button>
    </div>

    <div v-if="scope === 'all'" class="xq-filters">
      <el-input
        v-model="sku"
        clearable
        placeholder="SKU"
        @keyup.enter="fire"
        @clear="fire"
      />
      <el-input
        v-model="orderSn"
        clearable
        placeholder="采购单号"
        @keyup.enter="fire"
        @clear="fire"
      />
      <!-- 反馈 ⑭「不能通过搜索质检名字查询」。后端查不到这个人时回空列表，
           不是忽略这个条件 —— 名字打错和这人没报过异常，结果必须不一样。 -->
      <el-input
        v-model="reporter"
        clearable
        placeholder="报的人"
        @keyup.enter="fire"
        @clear="fire"
      />
      <el-button
        :type="pendingReturn ? 'primary' : ''"
        :plain="pendingReturn"
        @click="togglePending"
        >待退货</el-button
      >
    </div>

    <div v-loading="loading" class="xq-list">
      <button
        v-for="r in rows"
        :key="r.id"
        type="button"
        class="xq-row"
        :class="{ on: r.id === selectedId }"
        @click="emit('select', r.id)"
      >
        <span class="l1">
          <span class="sku">{{ r.sku || "—" }}</span>
          <span class="name">{{ r.product_name || "" }}</span>
          <span class="badge" :class="tone(r.status)">{{ r.status }}</span>
        </span>
        <span class="l2">
          <b
            >{{ r.exception_type || "异常" }} · {{ r.quantity_exception }} 件</b
          >
          · <span class="mono">{{ r.order_sn || "—" }}</span> ·
          <span v-if="r.reporter_name">{{ r.reporter_name }} </span
          >{{ fmtTime(r.reported_at) }} 报
        </span>
        <span v-if="scope === 'all'" class="l2"
          >负责人 {{ ownerLabel(r) }}</span
        >
        <span
          v-if="r.remaining_quantity > 0 && r.status !== '已关闭'"
          class="left"
          >还剩 {{ r.remaining_quantity }} 件没定</span
        >
      </button>
      <div v-if="!loading && !rows.length" class="xq-empty">
        {{
          scope === "mine" && segment === "待决策"
            ? "现在没有要你决定的异常单"
            : "这一段里没有单"
        }}
      </div>
    </div>
  </section>
</template>

<style scoped lang="scss">
.xq {
  overflow: hidden;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px;
}
.mono {
  font-family: var(--font-mono);
}
/* 分段控件:轨道用 sunken + 一圈 line,选中片白底(与点歌台那条经验一致,别用 base 底会糊) */
.xq-seg {
  display: flex;
  gap: 2px;
  padding: 4px;
  margin: 12px 12px 8px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: 10px;
}
.xq-tab {
  display: inline-flex;
  flex: 1;
  gap: 5px;
  align-items: center;
  justify-content: center;
  height: 30px;
  font: inherit;
  font-size: 13.5px;
  color: var(--ink-muted);
  white-space: nowrap;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 8px;
  .n {
    font-size: 12.5px;
    color: var(--ink-faint);
  }
  &.on {
    font-weight: 600;
    color: var(--ink-strong);
    background: var(--surface-panel);
    box-shadow: 0 1px 2px rgb(0 0 0 / 6%);
    .n {
      color: var(--brand-600);
    }
  }
  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }
}
.xq-filters {
  display: flex;
  gap: 8px;
  padding: 0 12px 10px;
  .el-input {
    flex: 1;
    min-width: 0;
  }
}
.xq-list {
  min-height: 160px;
  max-height: calc(100vh - 260px);
  overflow-y: auto;
}
/* 一行 = 一张单。原生 button:命中区够大、键盘可达(STYLE.md §5.1 / §5.3) */
.xq-row {
  position: relative;
  display: grid;
  gap: 3px;
  width: 100%;
  padding: 12px 14px 12px 16px;
  font: inherit;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-top: 1px solid var(--line);
  &:first-child {
    border-top: 0;
  }
  &:hover {
    background: var(--surface-inset);
  }
  &.on {
    background: var(--surface-sunken);
    &::before {
      position: absolute;
      top: 10px;
      bottom: 10px;
      left: 0;
      width: 3px;
      content: "";
      background: var(--brand-600);
      border-radius: 2px;
    }
  }
  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: -2px;
  }
  .l1 {
    display: flex;
    gap: 8px;
    align-items: baseline;
    min-width: 0;
  }
  .sku {
    font-size: 14.5px;
    font-weight: 600;
    color: var(--ink-strong);
  }
  .name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    font-size: 13.5px;
    color: var(--ink-muted);
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .l2 {
    font-size: 13.5px;
    color: var(--ink-muted);
    b {
      font-weight: 600;
      color: var(--ink-body);
    }
  }
  .left {
    font-size: 13px;
    font-weight: 600;
    color: var(--warning);
  }
}
.badge {
  display: inline-block;
  flex: none;
  padding: 1px 8px;
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.6;
  color: var(--ink-body);
  white-space: nowrap;
  border: 1px solid var(--line-strong);
  border-radius: 7px;
  &.todo {
    color: var(--warning);
    background: color-mix(in srgb, var(--warning) 10%, transparent);
    border-color: color-mix(in srgb, var(--warning) 45%, transparent);
  }
  &.doing {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 40%, transparent);
  }
  &.review {
    color: var(--ink-strong);
  }
  &.done {
    color: var(--success);
    border-color: color-mix(in srgb, var(--success) 40%, transparent);
  }
}
.xq-empty {
  padding: 26px 16px;
  font-size: 13.5px;
  color: var(--ink-faint);
  text-align: center;
}
</style>
