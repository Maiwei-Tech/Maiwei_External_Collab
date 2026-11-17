<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import type { TraceExceptionTrace } from "@/api/warehouse-trace";
import {
  traceExceptionHref,
  traceExceptionRecords,
  traceExceptionWarnings
} from "./traceExceptions";

const props = defineProps<{ data?: TraceExceptionTrace; stale?: boolean }>();
const records = computed(() => traceExceptionRecords(props.data));
const warnings = computed(() => traceExceptionWarnings(props.data));
const closed = computed(
  () => records.value.filter(record => record.status === "已关闭").length
);
const opened = ref(new Set<number>());
const list = ref<HTMLElement | null>(null);
const coreAvailable = computed(
  () => props.data?.availability.exceptions === "available"
);
watch(records, rows => {
  opened.value = new Set(
    [...opened.value].filter(id => rows.some(row => row.id === id))
  );
});

function toggle(id: number) {
  const next = new Set(opened.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  opened.value = next;
}
async function showRecord(id: number) {
  if (!records.value.some(record => record.id === id)) return;
  opened.value = new Set([...opened.value, id]);
  await nextTick();
  const button = list.value?.querySelector<HTMLButtonElement>(
    `button[data-exception-id="${id}"]`
  );
  button?.scrollIntoView({ block: "start" });
  button?.focus({ preventScroll: true });
}
function time(value?: string | null) {
  return value ? value.replace("T", " ").slice(0, 16) : "时间未记录";
}
defineExpose({ showRecord });
</script>

<template>
  <SectionCard
    class="trace-exceptions"
    variant="plain"
    title="相关异常"
    :inert="stale || undefined"
  >
    <p v-if="records.length || coreAvailable" class="te-summary">
      本次显示 <b>{{ records.length }}</b> 条 · 未关闭
      {{ records.length - closed }} · 已关闭 {{ closed }}
    </p>
    <p class="te-note">
      按异常单去重；货品流转状态与异常处理分别显示，数量不在不同商品之间相加。
    </p>
    <div v-if="warnings.length" class="te-warning" role="status">
      <p>异常资料尚未完整，已查到的记录保留。</p>
      <details>
        <summary>查看缺失说明</summary>
        <ul>
          <li v-for="warning in warnings" :key="warning">{{ warning }}</li>
        </ul>
      </details>
    </div>
    <p v-if="data?.truncated" class="te-warning" role="status">
      本次异常列表未全部显示，请补全单号或 SKU 缩小范围。
    </p>
    <div ref="list">
      <article v-for="record in records" :key="record.id" class="te-record">
        <button
          type="button"
          class="te-row"
          :data-exception-id="record.id"
          :aria-expanded="opened.has(record.id)"
          :aria-controls="`trace-exception-${record.id}`"
          @click="toggle(record.id)"
        >
          <span class="te-row-title"
            ><strong
              >异常 #{{ record.id }} · {{ record.sku || "货品未记录" }}</strong
            ><StatusBadge
              :tone="record.status === '已关闭' ? 'neutral' : 'warning'"
              >{{ record.status || "状态未记录" }}</StatusBadge
            ></span
          >
          <span
            >{{ record.exception_type || "异常类型未记录" }} ·
            {{
              record.quantity_exception == null
                ? "报异常数量未记录"
                : `报异常 ${record.quantity_exception} 件`
            }}
            · {{ record.order_sn || "采购归属未记录"
            }}<template v-if="record.product_name">
              · {{ record.product_name }}</template
            ></span
          >
          <span class="te-meta"
            >原登记人 {{ record.reported_by_name || "未记录" }} · 异常负责人
            {{ record.owner_name || "未记录" }}</span
          >
          <span
            v-if="record.relations.some(relation => relation.needs_review)"
            class="te-review"
            >含待核实关联，请先核对原记录</span
          >
          <span class="te-expand">{{
            opened.has(record.id) ? "收起过程" : "展开过程"
          }}</span>
        </button>
        <div
          v-if="opened.has(record.id)"
          :id="`trace-exception-${record.id}`"
          class="te-detail"
        >
          <dl class="te-facts">
            <dt>报异常</dt>
            <dd>
              {{
                record.quantity_exception == null
                  ? "数量未记录"
                  : `${record.quantity_exception} 件（原采购单位）`
              }}
            </dd>
            <dt>登记时间</dt>
            <dd>{{ time(record.reported_at) }}</dd>
          </dl>
          <p class="te-note">
            同一异常单可能包括多次登记，此处不是本箱新增或本次实际已办数量。
          </p>
          <h4>范围与来源</h4>
          <ul class="te-flat">
            <li
              v-for="(relation, index) in record.relations"
              :key="`${relation.kind}-${index}`"
            >
              {{ relation.label
              }}<template v-if="relation.logistics_no">
                · 箱号 {{ relation.logistics_no }}</template
              ><template v-if="relation.unit_id">
                · 单元 {{ relation.unit_id }}</template
              ><template v-if="relation.assembly_round_id">
                · 组装记录 {{ relation.assembly_round_id }}</template
              ><span v-if="relation.needs_review" class="te-review">
                · 关联待核实</span
              >
            </li>
          </ul>
          <p v-if="!record.relations.length" class="te-note">
            尚未确认具体包裹或作业记录，不据此补造关联。
          </p>
          <ul v-if="record.notes.length" class="te-notes">
            <li v-for="note in record.notes" :key="note">{{ note }}</li>
          </ul>
          <h4>处理意见与当前记录</h4>
          <ul v-if="record.handling.length" class="te-flat">
            <li v-for="handling in record.handling" :key="handling.id">
              <b>{{ handling.summary }}</b>
              <p>
                采购本条安排处理：{{
                  handling.quantity == null
                    ? "数量未记录"
                    : `${handling.quantity} 件（原采购单位）`
                }}
                · {{ handling.status || "状态未记录" }}
              </p>
              <p>当前接手质检：{{ handling.assignee?.name || "未记录" }}</p>
              <p>质检回复：{{ handling.reply_state || "未记录" }}</p>
              <p v-if="handling.warehouse_state">
                现场处理：{{ handling.warehouse_state }}
              </p>
              <p v-if="handling.return_state">
                退货：{{ handling.return_state }}
              </p>
              <p v-if="handling.resupply_state">
                补发：{{ handling.resupply_state }}
              </p>
              <span v-if="handling.legacy" class="te-meta"
                >历史标记按原记录展示，不补造实际办理或质检依据。</span
              >
            </li>
          </ul>
          <p v-else class="te-note">
            尚未读取到采购处理明细，请结合缺失说明核对原记录。
          </p>
          <h4>过程记录</h4>
          <ol v-if="record.history.length" class="te-history">
            <li v-for="event in record.history" :key="event.id">
              <div class="te-event-title">
                <b>{{ event.title }}</b
                ><span v-if="event.source === 'lingxing_manual'" class="te-meta"
                  >领星人工补记</span
                ><span v-else-if="event.source === 'legacy'" class="te-meta"
                  >历史记录</span
                ><span v-if="event.voided" class="te-review"
                  >已被更正或撤销，原记录保留</span
                >
              </div>
              <p v-if="event.detail" class="te-event-detail">
                {{ event.detail }}
              </p>
              <p class="te-meta">
                {{ event.kind === "return_done" ? "退货办理人" : "记录人" }}
                {{ event.recorded_by || "未记录" }} · {{ time(event.at) }}
              </p>
              <p
                v-if="['result', 'correct'].includes(event.kind)"
                class="te-meta"
              >
                实际办理人 {{ event.actual_handler || "未确认" }} · 实际办理时间
                {{ event.actual_at ? time(event.actual_at) : "未确认" }}
              </p>
            </li>
          </ol>
          <p v-else class="te-note">
            尚未读取到相应过程明细，请结合缺失说明核对原记录。
          </p>
          <p v-if="record.history_truncated" class="te-warning">
            过程记录未全部显示，可到原异常或联系当前负责人核对。
          </p>
          <a
            v-if="traceExceptionHref(record)"
            class="te-link"
            :href="traceExceptionHref(record)!"
            >查看原异常 →</a
          >
          <p v-else class="te-note">
            当前可查看此追溯摘要，原异常详情仍按原权限开放。
          </p>
        </div>
      </article>
    </div>
    <p v-if="!records.length" class="te-empty">
      {{
        warnings.length || data?.truncated
          ? "资料尚未完整，暂时无法确认相关异常，请重试或联系负责人核对。"
          : "本次未查到已关联异常，不据此判断全部货品正常。"
      }}
    </p>
  </SectionCard>
</template>

<style scoped>
.trace-exceptions {
  margin-bottom: 16px;
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}
.te-summary {
  margin: 0 0 8px;
  color: var(--ink-strong);
}
.te-note,
.te-meta {
  color: var(--ink-muted);
}
.te-note {
  margin: 8px 0;
  font-size: var(--text-reading);
  line-height: 1.65;
}
.te-warning {
  margin: 12px 0;
  padding: 12px;
  color: var(--warning-ink);
  background: var(--warning-bg);
  border-radius: var(--radius-control);
  font-size: var(--text-reading);
}
.te-warning p {
  margin: 0;
}
.te-warning summary {
  min-height: 44px;
  display: flex;
  align-items: center;
  cursor: pointer;
}
.te-warning ul {
  margin: 0;
  padding-left: 20px;
}
.te-record {
  border-top: 1px solid var(--line);
}
.te-row {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 6px;
  width: 100%;
  min-height: 44px;
  padding: 14px 0;
  text-align: left;
  font: inherit;
  line-height: 1.6;
  color: var(--ink-body);
  background: transparent;
  border: 0;
  cursor: pointer;
}
.te-row:hover {
  background: var(--surface-sunken);
}
.te-row:focus-visible,
.te-link:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}
.te-row-title,
.te-event-title {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 6px 12px;
}
.te-row-title strong {
  color: var(--ink-strong);
}
.te-row :deep(.portal-status) {
  font-size: var(--text-reading);
}
.te-expand {
  color: var(--ink-muted);
}
.te-review {
  color: var(--warning-ink);
}
.te-detail {
  padding: 0 0 16px;
}
.te-detail h4 {
  margin: 18px 0 8px;
  font-size: var(--text-reading);
  color: var(--ink-strong);
}
.te-facts {
  display: grid;
  grid-template-columns: minmax(0, 140px) minmax(0, 1fr);
  gap: 8px 12px;
  margin: 8px 0;
}
.te-facts dt {
  color: var(--ink-muted);
}
.te-facts dd {
  margin: 0;
}
.te-flat,
.te-history {
  list-style: none;
  margin: 0;
  padding: 0;
}
.te-flat > li,
.te-history > li {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
.te-flat p,
.te-history p {
  margin: 4px 0;
  line-height: 1.65;
}
.te-event-detail {
  white-space: pre-wrap;
}
.te-notes {
  margin: 12px 0;
  padding-left: 20px;
  color: var(--ink-muted);
}
.te-link {
  display: inline-flex;
  align-items: center;
  min-height: 44px;
  color: var(--brand-ink);
  text-underline-offset: 3px;
}
.te-empty {
  margin: 12px 0;
  color: var(--ink-muted);
}
@media (max-width: 640px) {
  .te-facts {
    grid-template-columns: minmax(0, 110px) minmax(0, 1fr);
  }
  .te-row-title {
    align-items: flex-start;
  }
  .te-detail {
    padding-bottom: 12px;
  }
}
</style>
