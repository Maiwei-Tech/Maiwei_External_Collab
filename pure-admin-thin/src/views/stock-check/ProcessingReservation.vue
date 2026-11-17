<script setup lang="ts">
import { computed, ref } from "vue";
import type { StockItem, StockPart } from "@/api/stock-check";
import {
  hasProcessingReservation,
  processingReference,
  processingReservationLabel
} from "./reservations";

defineOptions({ name: "StockProcessingReservation" });
const props = defineProps<{ stock: StockItem | StockPart }>();
const visible = ref(false);
const trigger = ref<HTMLButtonElement>();
const panel = ref<HTMLElement>();
const reservation = computed(() => props.stock.processing_reservation);
const reference = computed(() => processingReference(props.stock));
const unit = computed(() =>
  "combo" in props.stock && props.stock.combo ? "套" : "件"
);
function close() {
  visible.value = false;
  trigger.value?.focus({ preventScroll: true });
}
</script>

<template>
  <div v-if="hasProcessingReservation(stock)" class="sc-reservation-cell">
    <el-popover
      v-model:visible="visible"
      trigger="click"
      placement="bottom-end"
      :width="440"
      :persistent="false"
      :show-arrow="false"
      :popper-options="{
        strategy: 'fixed',
        modifiers: [
          { name: 'preventOverflow', options: { padding: 12, altAxis: true } }
        ]
      }"
      :popper-style="{ padding: '0', borderRadius: 'var(--radius-card)' }"
      role="dialog"
      :aria-label="`${stock.sku} 加工预留`"
      @after-enter="panel?.focus({ preventScroll: true })"
    >
      <template #reference>
        <button
          ref="trigger"
          type="button"
          class="sc-reservation-trigger"
          :aria-expanded="visible"
          aria-haspopup="dialog"
          :aria-label="`查看 ${stock.sku} 的加工预留`"
          @keydown.esc.stop.prevent="close"
        >
          {{ processingReservationLabel(stock)
          }}<IconifyIconOffline icon="ph/caret-down" />
        </button>
      </template>
      <section
        ref="panel"
        class="sc-reservation-panel"
        tabindex="-1"
        @keydown.esc.stop.prevent="close"
      >
        <header>
          <div>
            <strong>加工预留</strong
            ><span class="sc-reservation-sku">{{ stock.sku }}</span>
          </div>
          <button
            type="button"
            class="sc-reservation-close"
            aria-label="关闭加工预留"
            @click="close"
          >
            <IconifyIconOffline icon="ph/x" />
          </button>
        </header>
        <div class="sc-reservation-body">
          <p class="sc-reservation-summary">
            {{ processingReservationLabel(stock) }}
          </p>
          <p v-if="reference !== null">
            扣除已核预留后参考 <strong>{{ reference }} {{ unit }}</strong>
          </p>
          <p v-else-if="stock.combo_supply" class="sc-reservation-note">
            组合数量以本款采购和加工归属核验为准；下列子件预留仅供参考，不再重复扣减。
          </p>
          <p v-else class="sc-reservation-review">
            预留尚未核全，合计未扣除预留，请手动核对计划数量。
          </p>
          <p v-if="reservation?.note" class="sc-reservation-note">
            {{ reservation.note }}
          </p>
          <p v-if="reservation?.affected_parts?.length">
            涉及子件：{{
              reservation.affected_parts.join("、")
            }}。明细按子件件数展示。
          </p>
          <ol v-if="reservation?.details.length" class="sc-reservation-details">
            <li
              v-for="(detail, index) in reservation.details"
              :key="`${detail.ptp_sn}:${index}`"
            >
              <div class="sc-reservation-detail-title">
                <strong>{{ detail.ptp_sn || "加工计划待核" }}</strong
                ><span>{{ detail.verified ? "已核对" : "待核对" }}</span>
              </div>
              <dl>
                <dt>组合商品</dt>
                <dd>{{ detail.combo_sku || "未提供" }}</dd>
                <dt>预留数量</dt>
                <dd>
                  {{ detail.quantity }}
                  {{ reservation.affected_parts?.length ? "件（子件）" : unit }}
                </dd>
                <dt>采购单</dt>
                <dd>{{ detail.purchase_orders.join("、") || "对应待核" }}</dd>
                <dt>仓库 / 来源</dt>
                <dd>
                  {{
                    [detail.warehouse, detail.source]
                      .filter(Boolean)
                      .join(" · ") || "未提供"
                  }}
                </dd>
              </dl>
            </li>
          </ol>
        </div>
        <footer>
          核验时间 {{ reservation?.checked_at || "未知"
          }}<span>{{
            stock.combo_supply
              ? "组合不使用子件总量凑套；加工预留与不良异常分别核对。"
              : "原库存合计保留；加工预留与不良异常分别核对。"
          }}</span>
        </footer>
      </section>
    </el-popover>
    <span v-if="reference !== null" class="sc-reservation-reference"
      >扣预留后参考 {{ reference }} {{ unit }}</span
    >
  </div>
</template>

<style scoped lang="scss">
.sc-reservation-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: flex-end;
  margin-top: 6px;
}

.sc-reservation-trigger,
.sc-reservation-close {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  justify-content: center;
  min-height: 32px;
  font: inherit;
  font-size: var(--text-sm);
  cursor: pointer;
  border: 1px solid transparent;
  border-radius: var(--radius-control);
}

.sc-reservation-trigger {
  padding: 4px 8px;
  color: var(--warning-ink);
  background: var(--warning-bg);
}

.sc-reservation-trigger:hover {
  border-color: var(--warning);
}

.sc-reservation-trigger:focus-visible,
.sc-reservation-close:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}

.sc-reservation-reference {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.sc-reservation-panel {
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-body);
  text-align: left;
}

.sc-reservation-panel header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--line);
}

.sc-reservation-panel header strong {
  font-size: var(--text-base);
  color: var(--ink-strong);
}

.sc-reservation-sku {
  display: block;
  font-family: var(--font-mono);
  color: var(--ink-muted);
}

.sc-reservation-close {
  width: 32px;
  padding: 0;
  color: var(--ink-muted);
  background: transparent;
}

.sc-reservation-close:hover {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}

.sc-reservation-body {
  max-height: 420px;
  padding: 12px 16px;
  overflow: auto;
  overflow-wrap: anywhere;
}

.sc-reservation-body p {
  margin: 0 0 8px;
}

.sc-reservation-summary,
.sc-reservation-review {
  color: var(--warning-ink);
}

.sc-reservation-note {
  color: var(--ink-muted);
}

.sc-reservation-details {
  padding: 0;
  margin: 12px 0 0;
  list-style: none;
}

.sc-reservation-details li {
  padding: 12px 0;
  border-top: 1px solid var(--line);
}

.sc-reservation-detail-title {
  display: flex;
  gap: 12px;
  justify-content: space-between;
}

.sc-reservation-detail-title strong {
  font-family: var(--font-mono);
  font-weight: 600;
}

.sc-reservation-detail-title span {
  color: var(--ink-muted);
}

.sc-reservation-details dl {
  display: grid;
  grid-template-columns: 90px 1fr;
  gap: 6px 12px;
  margin: 8px 0 0;
}

.sc-reservation-details dt {
  color: var(--ink-muted);
}

.sc-reservation-details dd {
  margin: 0;
}

.sc-reservation-panel footer {
  padding: 10px 16px;
  color: var(--ink-muted);
  border-top: 1px solid var(--line);
}

.sc-reservation-panel footer span {
  display: block;
}
</style>
