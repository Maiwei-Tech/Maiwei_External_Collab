<script setup lang="ts">
import { computed, ref } from "vue";
import type { PopoverInstance } from "element-plus";
import type { StockItem, StockPart } from "@/api/stock-check";
import { hasInventorySources, inventorySourceName } from "./sources";

defineOptions({ name: "StockInventorySources" });
const props = defineProps<{ stock: StockItem | StockPart }>();
const visible = ref(false);
const popover = ref<PopoverInstance>();
const trigger = ref<HTMLButtonElement>();
const panel = ref<HTMLElement>();
const combo = computed(() => "combo" in props.stock && props.stock.combo);
const parts = computed(() => ("parts" in props.stock ? props.stock.parts : []));
const unit = computed(() => (combo.value ? "套" : "件"));
const number = (value: number | undefined) =>
  typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("zh-CN")
    : "未提供";
const totals = computed(() =>
  (["available", "transit"] as const).map(key => ({
    key,
    label: key === "available" ? "可用合计" : "待到货合计",
    total: number(props.stock[key]),
    finished: number(
      props.stock.inventory_sources?.reduce(
        (sum, source) => sum + source[key],
        0
      )
    ),
    components: number(
      "combo" in props.stock
        ? props.stock[
            key === "available" ? "components_available" : "components_transit"
          ]
        : undefined
    )
  }))
);
function close() {
  visible.value = false;
  trigger.value?.focus({ preventScroll: true });
}
</script>

<template>
  <el-popover
    ref="popover"
    v-model:visible="visible"
    trigger="click"
    placement="bottom-end"
    :width="460"
    :persistent="false"
    :show-arrow="false"
    :popper-options="{
      strategy: 'fixed',
      modifiers: [
        {
          name: 'preventOverflow',
          options: { padding: 12, altAxis: true, tether: false }
        }
      ]
    }"
    :popper-style="{ padding: '0', borderRadius: 'var(--radius-card)' }"
    role="dialog"
    :aria-label="`${stock.sku} 库存分布`"
    @after-enter="panel?.focus({ preventScroll: true })"
  >
    <template #reference>
      <button
        ref="trigger"
        type="button"
        class="sc-source-trigger"
        :aria-label="`查看 ${stock.sku} 的库存归属分布`"
        :aria-expanded="visible"
        aria-haspopup="dialog"
        @keydown.esc.stop.prevent="close"
      >
        分布<IconifyIconOffline icon="ph/caret-down" />
      </button>
    </template>
    <section
      ref="panel"
      class="sc-sources"
      tabindex="-1"
      @keydown.esc.stop.prevent="close"
    >
      <header class="sc-sources-heading">
        <div>
          <strong>库存分布</strong
          ><span class="sc-sources-sku">{{ stock.sku }}</span>
        </div>
        <button
          type="button"
          class="sc-sources-close"
          aria-label="关闭库存分布"
          @click="close"
        >
          <IconifyIconOffline icon="ph/x" />
        </button>
      </header>
      <div class="sc-sources-body">
        <div v-if="combo" class="sc-sources-totals">
          <div v-for="total in totals" :key="total.key">
            <span>{{ total.label }}</span>
            <div>
              <strong>{{ total.total }}</strong
              ><span>套</span>
            </div>
            <p v-if="stock.combo_supply">
              {{
                total.key === "available"
                  ? "仅已组装成品现货"
                  : `成品采购 ${total.finished} ＋ 本款加工计划 ${stock.combo_supply.pending_quantity ?? "待核对"}`
              }}
            </p>
            <p v-else>
              成品 {{ total.finished }} ＋ 子件配套 {{ total.components }}
            </p>
          </div>
        </div>
        <table
          class="sc-sources-table"
          :aria-label="`${stock.sku} ${combo ? '已组装整套' : '库存'}分布`"
        >
          <caption v-if="combo">
            已组装整套
          </caption>
          <thead>
            <tr>
              <th scope="col">库存归属</th>
              <th scope="col">可用 · {{ unit }}</th>
              <th scope="col">待到货 · {{ unit }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="source in stock.inventory_sources"
              :key="source.seller_id"
            >
              <th scope="row">{{ inventorySourceName(source) }}</th>
              <td :class="{ 'is-zero': source.available === 0 }">
                {{ number(source.available) }}
              </td>
              <td :class="{ 'is-zero': source.transit === 0 }">
                {{ number(source.transit) }}
              </td>
            </tr>
          </tbody>
        </table>
        <details
          v-if="parts.length"
          class="sc-sources-parts"
          @toggle="popover?.popperRef?.popperInstanceRef?.update()"
        >
          <summary>
            <IconifyIconOffline icon="ph/caret-right" /><span>查看子件来源</span
            ><span>{{ parts.length }} 款</span>
          </summary>
          <p class="sc-sources-note">
            {{
              stock.combo_supply
                ? "以下是子件 SKU 总库存，不代表全部归属本款；组合数量仅按本款采购和加工计划核对。"
                : "子件按配比凑套，可跨店铺与公共库存配套。"
            }}
          </p>
          <div v-for="part in parts" :key="part.sku" class="sc-sources-part">
            <div class="sc-sources-part-title">
              <strong>{{ part.sku }}</strong
              ><span>每套 {{ part.per_set }} 件</span>
            </div>
            <table
              v-if="hasInventorySources(part)"
              class="sc-sources-table"
              :aria-label="`${part.sku} 子件库存分布`"
            >
              <thead>
                <tr>
                  <th scope="col">库存归属</th>
                  <th scope="col">可用 · 件</th>
                  <th scope="col">待到货 · 件</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="source in part.inventory_sources"
                  :key="source.seller_id"
                >
                  <th scope="row">{{ inventorySourceName(source) }}</th>
                  <td :class="{ 'is-zero': source.available === 0 }">
                    {{ number(source.available) }}
                  </td>
                  <td :class="{ 'is-zero': source.transit === 0 }">
                    {{ number(source.transit) }}
                  </td>
                </tr>
              </tbody>
            </table>
            <p v-else class="sc-sources-note">重新查询后可查看归属</p>
          </div>
        </details>
      </div>
      <footer>所选仓库合计 · 公共库存只计一次</footer>
    </section>
  </el-popover>
</template>

<style scoped lang="scss">
.sc-source-trigger,
.sc-sources-close {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-height: 32px;
  padding: 0 6px;
  font: inherit;
  font-size: var(--text-sm);
  color: var(--ink-muted);
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: var(--radius-control);

  &:hover,
  &[aria-expanded="true"] {
    color: var(--ink-strong);
    background: var(--surface-sunken);
  }

  &:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
  }
}

.sc-source-trigger {
  gap: 2px;
}

.sc-sources-close {
  width: 32px;
  font-size: var(--text-md);
}

.sc-sources {
  font-size: var(--text-base);
  line-height: 1.5;
  color: var(--ink-body);
  outline: none;
}

.sc-sources-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px 12px 20px;
  border-bottom: 1px solid var(--line);

  > div {
    display: flex;
    gap: 12px;
    align-items: baseline;
    min-width: 0;
  }

  strong {
    flex-shrink: 0;
    font-size: var(--text-md);
    color: var(--ink-strong);
  }
}

.sc-sources-sku {
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  color: var(--ink-muted);
  white-space: nowrap;
}

.sc-sources-body {
  max-height: min(60vh, 540px);
  padding: 4px 20px 8px;
  overflow: auto;
  overscroll-behavior: contain;
}

.sc-sources-totals {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 20px;
  padding: 12px 0 16px;
  margin-bottom: 12px;
  border-bottom: 1px solid var(--line);

  > div > span,
  p {
    font-size: var(--text-reading);
    color: var(--ink-muted);
  }

  > div > div {
    display: flex;
    gap: 6px;
    align-items: baseline;
    margin: 4px 0;
  }

  strong {
    font-size: var(--text-xl);
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }

  p {
    margin: 0;
  }
}

.sc-sources-table {
  width: 100%;
  table-layout: fixed;
  border-collapse: collapse;

  caption {
    padding-bottom: 10px;
    font-weight: 600;
    color: var(--ink-strong);
    text-align: left;
  }

  th,
  td {
    height: 38px;
    padding: 6px 0 6px 12px;
    text-align: right;
  }

  th:first-child {
    width: 46%;
    padding-left: 0;
    text-align: left;
    overflow-wrap: anywhere;
  }

  thead th {
    font-size: var(--text-reading);
    font-weight: 400;
    color: var(--ink-muted);
  }

  tbody th {
    font-weight: 500;
  }

  tbody tr + tr {
    border-top: 1px solid var(--line);
  }

  td {
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--ink-strong);
  }

  td.is-zero {
    font-weight: 400;
    color: var(--ink-muted);
  }
}

.sc-sources-parts {
  padding-top: 8px;
  margin-top: 8px;
  border-top: 1px solid var(--line);

  summary {
    display: flex;
    gap: 8px;
    align-items: center;
    min-height: 36px;
    cursor: pointer;
    list-style: none;
  }

  summary::-webkit-details-marker {
    display: none;
  }

  summary > span:last-child {
    margin-left: auto;
    color: var(--ink-muted);
  }

  summary:focus-visible {
    outline: 2px solid var(--brand-600);
    outline-offset: 2px;
    border-radius: var(--radius-control);
  }

  &[open] summary > svg {
    rotate: 90deg;
  }
}

.sc-sources-note {
  margin: 6px 0 12px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.sc-sources-part {
  padding: 12px 0;
  border-top: 1px solid var(--line);
}

.sc-sources-part-title {
  display: flex;
  gap: 12px;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 6px;
}

.sc-sources-part-title strong {
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}

.sc-sources-part-title > span {
  flex-shrink: 0;
  color: var(--ink-muted);
}

.sc-sources footer {
  padding: 10px 20px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  border-top: 1px solid var(--line);
}
</style>
