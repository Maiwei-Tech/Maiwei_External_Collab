<script setup lang="ts">
/**
 * 产品生命全周期 — 物流渠道洞察。
 *
 * 页面本体是后端 serve 的静态页(backend/product_lifecycle/public/*.html),
 * 这里只做一个 iframe 壳 + 子页切换,和「运营工作台 / 发货审批」同一套路:
 * 原生页零改造、fetch 走同域 /api/product-lifecycle/*,cookie 自动带。
 *
 * showLink:false → 路由注册但不进左菜单;菜单入口由 tools 表控制,
 * 可见性由 menu_key=product_lifecycle 的 ACL 决定。
 */
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import QuoteImportWorkbench from "./QuoteImportWorkbench.vue";
import { quoteImportApi } from "@/api/logistics-quote-import";

defineOptions({ name: "ProductLifecycle" });

const TABS = [
  { key: "index", label: "物流 BI", desc: "比价 / 时效 / 稳定性 三维打分" },
  { key: "map", label: "轨迹地图", desc: "大圆航线 + 节点时间轴" },
  {
    key: "quotes",
    label: "每周报价",
    desc: "周报价 / 品名费 / 参考时效 / 原始资料"
  }
];

const route = useRoute();
const active = ref("index");
const capabilities = ref({ can_manage: false, ai_configured: false });
const capabilityError = ref("");
onMounted(async () => {
  try {
    capabilities.value = await quoteImportApi.capabilities();
    if (route.query.tab === "quote-import" && capabilities.value.can_manage)
      active.value = "quote-import";
  } catch {
    capabilityError.value = "报价维护权限读取失败，请刷新重试。";
  }
});
const hint = computed(() =>
  active.value === "quote-import"
    ? "数据源：物流商原表与已核对报价版本"
    : active.value === "quotes"
      ? "数据源：运营汇总报价、货代原始资料与调价通知"
      : "数据源 logistics_plan(只读)· 今年至今全部发货票"
);
// 加时间戳:静态页已是 no-cache,但切子页时强制重挂 iframe,避免浏览器复用旧文档
const src = computed(
  () => `/product-lifecycle-app/${active.value}.html?_t=${Date.now()}`
);
</script>

<template>
  <div class="plc">
    <div class="plc-bar">
      <button
        v-for="t in TABS"
        :key="t.key"
        :class="['plc-tab', { on: active === t.key }]"
        :title="t.desc"
        @click="active = t.key"
      >
        {{ t.label }}
      </button>
      <button
        v-if="capabilities.can_manage"
        :class="['plc-tab', { on: active === 'quote-import' }]"
        @click="active = 'quote-import'"
      >
        报价上传与发布
      </button>
      <span class="plc-hint">{{ hint }}</span>
    </div>
    <p v-if="capabilityError" role="alert">{{ capabilityError }}</p>
    <div
      v-if="active === 'quote-import' && capabilities.can_manage"
      class="plc-workbench"
    >
      <QuoteImportWorkbench :ai-configured="capabilities.ai_configured" />
    </div>
    <iframe v-else :key="active" :src="src" class="plc-frame" frameborder="0" />
  </div>
</template>

<style scoped>
.plc {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 120px);
  min-height: 560px;
}
.plc-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 0 0 10px;
}
.plc-tab {
  flex-shrink: 0;
  padding: 6px 16px;
  border: 1px solid var(--el-border-color);
  border-radius: 8px;
  background: var(--el-bg-color);
  color: var(--el-text-color-regular);
  font-size: 14px;
  cursor: pointer;
}
.plc-tab:hover {
  border-color: var(--el-color-primary);
}
.plc-tab.on {
  background: var(--el-color-primary);
  border-color: var(--el-color-primary);
  color: #fff;
}
.plc-hint {
  margin-left: auto;
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
.plc-frame {
  flex: 1;
  width: 100%;
  border-radius: 10px;
  /* 底色跟着页面走:生命周期页是苹果那套浅底毛玻璃,给深色底会在加载时闪一下黑 */
  background: transparent;
}
.plc-workbench {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 0 4px 16px;
}
</style>
