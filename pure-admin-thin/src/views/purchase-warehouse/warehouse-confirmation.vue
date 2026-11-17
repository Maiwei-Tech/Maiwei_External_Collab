<script setup lang="ts">
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { useDark } from "@pureadmin/utils";
import PageHeader from "@/components/portal/PageHeader.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import { useWarehouseConfirmationCount } from "@/layout/components/lay-sidebar/components/useWarehouseConfirmationCount";
import ExceptionCenter from "./exception-center.vue";

defineOptions({ name: "WarehouseConfirmation" });

type ConfirmationTab = "product" | "exception";
const route = useRoute();
const router = useRouter();
const { isDark } = useDark();
const currentTab = computed<ConfirmationTab>(() =>
  route.query.tab === "exception" ? "exception" : "product"
);
const {
  productCount,
  exceptionCount,
  refresh: refreshCounts
} = useWarehouseConfirmationCount();
const options = computed(() => [
  {
    label: "新品确认",
    value: "product" as const,
    count: productCount.value || undefined
  },
  {
    label: "异常处理",
    value: "exception" as const,
    count: exceptionCount.value || undefined
  }
]);
const visited = ref({ product: false, exception: false });
const selectedTab = computed({
  get: () => currentTab.value,
  set: (tab: ConfirmationTab) => {
    // 保留两个业务自己的定位参数；只切 Tab 不重建页面或丢弃输入。
    void router.replace({
      path: route.path,
      query: { ...route.query, tab },
      hash: route.hash
    });
  }
});

function positiveId(value: unknown): number | undefined {
  if (typeof value !== "string" || !/^\d+$/.test(value)) return;
  const id = Number(value);
  return Number.isSafeInteger(id) && id > 0 ? id : undefined;
}
const exceptionId = computed(() => positiveId(route.query.id));
const frameSrc = computed(() => {
  const query = new URLSearchParams({ embedded: "1" });
  const unit = positiveId(route.query.unit);
  if (unit) query.set("unit", String(unit));
  return `/purchase-warehouse-app/qc-review.html?${query}`;
});
const frame = ref<HTMLIFrameElement>();
const frameLoading = ref(true);
const frameHeight = ref(240);
let frameObserver: ResizeObserver | undefined;
let frameDocument: Document | undefined;

function pendingChanged() {
  void refreshCounts();
}

function syncFrameTheme() {
  frame.value?.contentDocument?.documentElement.classList.toggle(
    "dark",
    isDark.value
  );
}

function measureFrame() {
  if (currentTab.value !== "product") return;
  const wrap = frame.value?.contentDocument?.querySelector(".wrap");
  if (!wrap || !frame.value) return;
  const contentHeight = Math.ceil(wrap.getBoundingClientRect().height);
  if (!contentHeight) return;
  const bottomBar =
    Number.parseFloat(
      getComputedStyle(frame.value).getPropertyValue("--mobile-tabbar-h")
    ) || 0;
  const available = Math.max(
    240,
    window.innerHeight -
      Math.max(0, frame.value.getBoundingClientRect().top) -
      bottomBar -
      24
  );
  // 大图和反馈浮层定位在 iframe 视口内；长队列在内部滚动。
  frameHeight.value = Math.min(contentHeight, available);
}

function frameLoaded() {
  frameLoading.value = false;
  syncFrameTheme();
  frameObserver?.disconnect();
  frameDocument?.removeEventListener(
    "warehouse-confirmation-updated",
    pendingChanged
  );
  frameDocument = frame.value?.contentDocument ?? undefined;
  frameDocument?.addEventListener(
    "warehouse-confirmation-updated",
    pendingChanged
  );
  const wrap = frame.value?.contentDocument?.querySelector(".wrap");
  if (wrap) {
    frameObserver = new ResizeObserver(measureFrame);
    frameObserver.observe(wrap);
  }
  measureFrame();
}

watch(isDark, syncFrameTheme);
watch(frameSrc, () => {
  frameLoading.value = true;
});
watch(
  currentTab,
  async tab => {
    const alreadyMounted = visited.value[tab];
    visited.value[tab] = true;
    if (tab === "product" && alreadyMounted && !frameLoading.value) {
      await nextTick();
      measureFrame();
      // 沿用新品页的保留草稿刷新，不重新加载 iframe。
      frame.value?.contentDocument?.dispatchEvent(
        new Event("warehouse-confirmation-activate")
      );
    }
  },
  { immediate: true }
);
onMounted(() => window.addEventListener("resize", measureFrame));
onBeforeUnmount(() => {
  frameObserver?.disconnect();
  frameDocument?.removeEventListener(
    "warehouse-confirmation-updated",
    pendingChanged
  );
  window.removeEventListener("resize", measureFrame);
});
</script>

<template>
  <div class="warehouse-confirmation">
    <PageHeader title="仓库确认">
      <SegmentedControl
        v-model="selectedTab"
        :options="options"
        aria-label="仓库确认业务"
      />
    </PageHeader>

    <div
      v-if="visited.product"
      v-show="currentTab === 'product'"
      v-loading="frameLoading"
      class="confirmation-product"
      aria-label="新品确认"
    >
      <iframe
        ref="frame"
        :src="frameSrc"
        :style="{ height: `${frameHeight}px` }"
        title="新品确认"
        class="confirmation-frame"
        @load="frameLoaded"
      />
    </div>
    <ExceptionCenter
      v-if="visited.exception"
      v-show="currentTab === 'exception'"
      embedded
      :active="currentTab === 'exception'"
      :exception-id="exceptionId"
      @pending-changed="pendingChanged"
    />
  </div>
</template>

<style scoped lang="scss">
.warehouse-confirmation {
  min-width: 0;
}

.confirmation-product {
  min-width: 0;
}

.confirmation-frame {
  display: block;
  width: 100%;
  border: 0;
}
</style>
