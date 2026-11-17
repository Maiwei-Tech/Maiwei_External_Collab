<script setup lang="ts">
import { ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { http } from "@/utils/http";
import { amazonListingUrl } from "../model";
const props = defineProps<{
  sid: string;
  asin: string;
  sellerSku: string;
  shop: string;
}>();
interface Child {
  asin: string;
  sellerSku: string;
  localSku: string;
  title: string;
  size: string | null;
  color: string | null;
  theme?: string | null;
  attributes?: { name: string; value: string }[];
  fbaSellable: number | null;
  fbaInTransit: number | null;
  inventorySyncedAt: string | null;
  inventorySource: string | null;
  sales14: number | null;
  sales30: number | null;
  price: number | null;
  currency: string;
  syncedAt: string | null;
}
const data = ref<{
  parentAsin: string | null;
  parentMskus: string[];
  items: Child[];
} | null>(null);
const loading = ref(false),
  error = ref("");
const router = useRouter(),
  route = useRoute();
let sequence = 0;
async function load() {
  const current = ++sequence;
  data.value = null;
  error.value = "";
  if (!props.sid || !props.asin || !props.sellerSku) return;
  loading.value = true;
  try {
    const response = await http.request<any>(
      "get",
      `/api/restock-board/detail/${encodeURIComponent(props.asin)}/variants`,
      { params: { sid: props.sid, seller_sku: props.sellerSku } }
    );
    if (current === sequence) data.value = response.data ?? response;
  } catch {
    if (current === sequence)
      error.value = "变体关系未获取到，不代表没有其他子体。";
  } finally {
    if (current === sequence) loading.value = false;
  }
}
watch(() => [props.sid, props.asin, props.sellerSku], load, {
  immediate: true
});
function analyze(child: Child) {
  router.push({
    path: route.path,
    query: {
      ...route.query,
      asin: child.asin,
      sellerSku: child.sellerSku,
      localSku: child.localSku
    }
  });
}
</script>
<template>
  <section v-if="loading || error || data?.parentAsin" class="variant-family">
    <h4>变体关系与子体对比</h4>
    <p v-if="loading">正在读取同店铺变体…</p>
    <p v-else-if="error">
      {{ error }} <el-button link @click="load">重试</el-button>
    </p>
    <template v-else-if="data">
      <p>
        父 ASIN：{{ data.parentAsin }} · 父体 MSKU：{{
          data.parentMskus.join("、") || "未同步"
        }}
        · {{ data.items.length }} 个子体
      </p>
      <div class="variant-table">
        <table>
          <thead>
            <tr>
              <th>子体 / MSKU</th>
              <th>尺码 / 颜色</th>
              <th>近14天销量</th>
              <th>近30天销量</th>
              <th>FBA 可售库存</th>
              <th>在途库存</th>
              <th>售价</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="child in data.items"
              :key="child.sellerSku"
              :class="{ selected: child.sellerSku === sellerSku }"
            >
              <td>
                <strong
                  >{{ child.localSku }}
                  <span v-if="child.sellerSku === sellerSku"
                    >· 当前子体</span
                  ></strong
                >
                <div>{{ child.asin }} · {{ child.sellerSku }}</div>
                <details>
                  <summary>商品标题与同步时间</summary>
                  {{ child.title }}
                  <p>{{ child.syncedAt || "同步时间未知" }}</p>
                  <p>
                    库存来源：{{ child.inventorySource || "未取得" }} ·
                    {{ child.inventorySyncedAt || "同步时间未知" }}
                  </p>
                </details>
              </td>
              <td>
                <div>尺码：{{ child.size || "未提供" }}</div>
                <div>颜色：{{ child.color || "未提供" }}</div>
                <details v-if="child.theme || child.attributes?.length">
                  <summary>变体属性</summary>
                  <p>主题：{{ child.theme || "未提供" }}</p>
                  <div v-for="attr in child.attributes" :key="attr.name">
                    {{ attr.name }}：{{ attr.value }}
                  </div>
                </details>
              </td>
              <td>{{ child.sales14 ?? "—" }}</td>
              <td>{{ child.sales30 ?? "—" }}</td>
              <td>{{ child.fbaSellable ?? "—" }}</td>
              <td>{{ child.fbaInTransit ?? "—" }}</td>
              <td>{{ child.price ?? "—" }} {{ child.currency }}</td>
              <td>
                <el-button link type="primary" @click="analyze(child)"
                  >分析子体</el-button
                ><a
                  :href="
                    amazonListingUrl({ asin: child.asin, shop }) || undefined
                  "
                  target="_blank"
                  rel="noopener"
                  >查看前台 ↗</a
                >
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <details>
        <summary>数据说明</summary>
        <p>
          同店铺、同父 ASIN 的领星 Listing
          同步数据，销量和售价不代表实时值。父体只展示关系，不作为可售商品。父体
          MSKU、尺码、颜色、主题及原始属性来自领星同步字段；未提供的属性不从名称猜测。FBA
          可售和在途库存沿用经营看板取数口径：按店铺归属库存池、ASIN 和 MSKU
          匹配 fba_v2，缺失时使用该店铺近 72 小时内最新 fba_history
          快照。在途＝已发货在途＋接收中，不含计划入库和预留。数量单位为件；缺少数据展示
          —，不当作
          0。共享库存不可跨店相加；库存来源和时间可展开查看，均非实时查询。销速、利润和广告请进入各子体分析核验。
        </p>
      </details>
    </template>
  </section>
</template>
<style scoped>
.variant-family {
  margin-block: 12px;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: var(--radius-md);
  color: var(--ink-strong);
  font-size: var(--text-base);
  background: var(--surface-panel);
}
h4 {
  margin: 0 0 8px;
  font-size: var(--text-base);
}
p {
  line-height: 1.6;
}
.variant-table {
  overflow-x: auto;
}
table {
  width: 100%;
  border-collapse: collapse;
}
th,
td {
  padding: 10px;
  text-align: left;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
}
th {
  background: var(--surface-sunken);
}
td:first-child {
  min-width: 260px;
  overflow-wrap: anywhere;
}
.selected {
  background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
}
a,
summary {
  color: var(--brand-ink);
  cursor: pointer;
}
td:last-child {
  min-width: 100px;
}
a {
  display: block;
}
</style>
