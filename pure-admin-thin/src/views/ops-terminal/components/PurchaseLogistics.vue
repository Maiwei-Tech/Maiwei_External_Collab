<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  purchaseSource,
  type PurchaseIdentity,
  type PurchaseSource
} from "@/api/purchase-actions";

import PurchaseTraceHistory from "./PurchaseTraceHistory.vue";

const props = defineProps<{ identity: PurchaseIdentity }>();
const source = ref<PurchaseSource>();
const loading = ref(false);
const error = ref("");
const page = ref(1);
let generation = 0;
const orders = computed(() => source.value?.orders || []);
const visible = computed(() =>
  orders.value.slice((page.value - 1) * 10, page.value * 10)
);
async function load() {
  const current = ++generation;
  source.value = undefined;
  page.value = 1;
  error.value = "";
  loading.value = false;
  if (!Object.values(props.identity).every(Boolean)) return;
  loading.value = true;
  try {
    const result = await purchaseSource({ ...props.identity });
    if (current === generation) source.value = result;
  } catch {
    if (current === generation)
      error.value = "采购物流读取失败，请重试；不代表没有发货。";
  } finally {
    if (current === generation) loading.value = false;
  }
}
defineExpose({ reload: load });
watch(() => JSON.stringify(props.identity), load, { immediate: true });
onBeforeUnmount(() => {
  generation++;
});
</script>

<template>
  <section class="purchase-logistics">
    <div class="logistics-head">
      <h4>
        采购物流 · 国内仓 <small>{{ orders.length }} 单</small>
      </h4>
      <el-button class="studio-ghost" :loading="loading" @click="load"
        >刷新物流记录</el-button
      >
    </div>
    <p v-if="loading">正在读取已同步物流…</p>
    <p v-else-if="error" role="alert">{{ error }}</p>
    <template v-else-if="source">
      <p v-if="!source.public_allowed">
        公共采购未授权：当前仅显示本店采购。请联系管理员核对商品开发人及公共采购权限。
      </p>
      <div v-if="orders.length" class="logistics-table">
        <table>
          <thead>
            <tr>
              <th>采购单 / 计划</th>
              <th>商品 / 仓库</th>
              <th>采购 / 到货状态</th>
              <th>采购 / 待到货 / 已入库</th>
              <th>物流公司 / 运单号 / 签收状态</th>
              <th>同步时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="order in visible" :key="order.order_sn">
              <td>
                <strong>{{ order.order_sn }}</strong>
                <div
                  v-for="plan in [
                    ...new Set(order.items.flatMap(item => item.plan_sns))
                  ]"
                  :key="plan"
                >
                  {{ plan }}
                </div>
                <div v-if="!order.items.some(item => item.plan_sns.length)">
                  计划关联待核实
                </div>
              </td>
              <td>
                <div v-for="(item, i) in order.items" :key="i">
                  {{ item.sku }} · {{ item.warehouse || "仓库待核" }}
                </div>
              </td>
              <td>
                {{ order.purchase_status || "待核验" }}<br />{{
                  order.arrival_status || "待核验"
                }}
              </td>
              <td>
                <div v-for="(item, i) in order.items" :key="i">
                  {{ item.purchased ?? "—" }} / {{ item.pending ?? "—" }} /
                  {{ item.entered ?? "—" }}
                  <details>
                    <summary>退换货依据</summary>
                    退货 {{ item.returned ?? "—" }} / 换货
                    {{ item.exchanged ?? "—" }}
                  </details>
                </div>
              </td>
              <td>
                <div v-for="log in order.logistics" :key="log.id">
                  {{ log.company || "物流公司未提供" }}<br /><span
                    class="tracking"
                    >{{ log.tracking || "运单号未提供" }}</span
                  ><br />{{
                    log.trace?.status === "signed"
                      ? "已签收"
                      : log.trace?.status === "warehouse_received"
                        ? "仓库已签收"
                        : log.trace?.status === "not_confirmed"
                          ? "未确认签收"
                          : log.trace?.status === "unavailable"
                            ? "查询失败"
                            : "未查询签收"
                  }}
                  <div v-if="log.trace?.signed_at">
                    签收：{{
                      log.trace.signed_at.replace("T", " ").slice(0, 19)
                    }}
                  </div>
                  <div
                    v-if="log.trace?.status === 'signed'"
                    class="signed-detail"
                  >
                    签收详情：{{
                      log.trace.signed_detail ||
                      "此结果未包含签收详情，可重新查询。"
                    }}
                  </div>
                  <PurchaseTraceHistory :trace="log.trace" />
                  <div v-if="log.trace?.queried_at">
                    查询：{{ log.trace.queried_at }}
                  </div>
                </div>
                <span v-if="!order.logistics.length"
                  >未同步物流，不代表未发货</span
                >
              </td>
              <td>{{ order.updated_at || "未知" }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else>
        {{
          source.public_allowed
            ? "授权范围内暂无采购单记录，不能据此判断未发货。"
            : "未取得可展示的本店采购单；公共采购需核对权限后查看。"
        }}
      </p>
      <el-pagination
        v-if="orders.length > 10"
        v-model:current-page="page"
        :page-size="10"
        :total="orders.length"
        layout="total, prev, pager, next"
      />
      <p v-if="source.truncated">
        仅读取最近 50 条计划、200 条采购子项，非全部历史记录。
      </p>
    </template>
  </section>
</template>

<style scoped>
.purchase-logistics {
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.logistics-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin: 16px 0;
}
h4 {
  margin: 0;
  font-size: var(--text-base);
}
small {
  color: var(--ink-muted);
  font-size: var(--text-base);
  font-weight: normal;
}
p {
  line-height: 1.65;
}
.logistics-table {
  overflow-x: auto;
}
table {
  width: 100%;
  border-collapse: collapse;
}
th,
td {
  padding: 12px;
  text-align: left;
  vertical-align: top;
  border-bottom: 1px solid var(--line);
  line-height: 1.65;
  min-width: 120px;
}
th {
  background: var(--surface-sunken);
}
.signed-detail {
  width: 300px;
  max-width: 100%;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.tracking {
  font-family: var(--font-mono);
  overflow-wrap: anywhere;
}
</style>
