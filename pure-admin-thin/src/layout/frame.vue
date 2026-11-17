<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { useRoute } from "vue-router";
import { useDark } from "@pureadmin/utils";
import { ref, unref, watch, onMounted, nextTick } from "vue";

defineOptions({
  name: "LayFrame"
});

const props = defineProps<{
  frameInfo?: {
    frameSrc?: string;
    fullPath?: string;
  };
}>();

const { t } = useI18n();
const { isDark } = useDark();
const loading = ref(true);
const currentRoute = useRoute();
const frameSrc = ref<string>("");
const frameRef = ref<HTMLElement | null>(null);
const fallbackTimer = ref<number | null>(null);

function buildFrameSrc(baseSrc?: string, addReloadToken = false) {
  if (!baseSrc) return "";
  const url = new URL(baseSrc, window.location.origin);
  Object.entries(currentRoute.query).forEach(([key, value]) => {
    if (value === null || value === undefined) return;
    const values = Array.isArray(value) ? value : [value];
    values.forEach(item => {
      if (item === null || item === undefined) return;
      url.searchParams.set(key, item);
    });
  });
  if (addReloadToken) {
    url.searchParams.set("t", `${Date.now()}`);
  }
  return `${url.pathname}${url.search}${url.hash}`;
}

if (unref(currentRoute.meta)?.frameSrc) {
  frameSrc.value = buildFrameSrc(unref(currentRoute.meta)?.frameSrc as string);
}

function clearFallbackTimer() {
  if (fallbackTimer.value !== null) {
    clearTimeout(fallbackTimer.value);
    fallbackTimer.value = null;
  }
}

function hideLoading() {
  loading.value = false;
  clearFallbackTimer();
}

/**
 * 把门户的暗色状态同步进 iframe 内的文档(内嵌 H5:receive.html / qc.html)。
 *
 * 这些 H5 的暗色触发是 `html.dark` 类(见 backend/purchase_warehouse/public/
 * portal-tokens.css),刻意没用 @media (prefers-color-scheme: dark):Chrome 不把
 * embedder 的 color-scheme 传给 iframe,子文档只认「操作系统」深浅色,而门户主题
 * 是 html.dark 驱动、默认浅色 —— 两者一冲突就双向错配(深色 OS + 浅色门户 = 白门户
 * 里嵌一块纯黑 H5)。跟着 html.dark 走才能恒与门户一致。
 *
 * iframe 与门户同源,可直接写 contentDocument。失败一律静默降级:拿不到文档 →
 * 没有 .dark 类 → H5 保持浅色 = 与本次改造前逐像素一致,零回归。这正是选 html.dark
 * 而不是 prefers-color-scheme 的关键理由(后者失败时反而会黑掉)。
 */
function syncFrameTheme() {
  try {
    // 未加载完 / 跨源(本组件也承载外链 iframe 路由)时为 null 或直接抛
    const doc = (unref(frameRef) as HTMLIFrameElement | null)?.contentDocument;
    doc?.documentElement.classList.toggle("dark", isDark.value);
  } catch {
    /* 跨源或被浏览器策略拦截 —— 静默降级,H5 保持浅色 */
  }
}

function onFrameLoad() {
  hideLoading();
  syncFrameTheme();
}

function init() {
  nextTick(() => {
    const iframe = unref(frameRef);
    if (!iframe) return;
    const _frame = iframe as any;
    if (_frame.attachEvent) {
      _frame.attachEvent("onload", onFrameLoad);
    } else {
      iframe.onload = onFrameLoad;
    }
  });
}

// 用户切主题时 iframe 不重载,必须响应式补一次同步(useDark 走 MutationObserver)
watch(isDark, syncFrameTheme);

let isRedirect = false;

watch(
  () => currentRoute.fullPath,
  path => {
    if (
      currentRoute.name === "Redirect" &&
      props.frameInfo?.fullPath &&
      path.includes(props.frameInfo.fullPath)
    ) {
      isRedirect = true;
      loading.value = true;
      return;
    }
    if (props.frameInfo?.fullPath === path && isRedirect) {
      loading.value = true;
      clearFallbackTimer();
      frameSrc.value = buildFrameSrc(props.frameInfo.frameSrc, true);
      fallbackTimer.value = window.setTimeout(() => {
        if (loading.value) {
          hideLoading();
        }
      }, 1500);
      isRedirect = false;
    }
  },
  { immediate: true }
);

onMounted(() => {
  init();
});
</script>

<template>
  <div
    v-loading="loading"
    class="frame"
    :element-loading-text="t('status.pureLoad')"
  >
    <iframe ref="frameRef" :src="frameSrc" class="frame-iframe" />
  </div>
</template>

<style lang="scss" scoped>
.frame {
  position: absolute;
  inset: 0;

  /* 由顶层文档代 iframe 让出安全区：iframe 内嵌文档的 env(safe-area-inset-*) 规范未
     定义、Chrome 恒返回 0（w3c/csswg-drafts#4670），两个 H5 自己那份 viewport-fit=cover
     的 meta 在 iframe 里也不作数。

     注意：这三行当前恒为 0，等于 no-op。env(safe-area-inset-*) 只有在「顶层文档」声明
     viewport-fit=cover 时才返回非 0，而本 SPA 的 index.html viewport meta 里没有 cover
     （整个 index.html / src / public 都没有）→ 在任何设备上、包括有刘海的 iPhone，
     这里都拿不到非 0 inset。

     也因此，iOS 默认的 viewport-fit=auto(≈contain) 下浏览器自己就把布局视口内缩到了
     安全区以内，底部固定元素（如 H5 的确认收货按钮）本来就不会被 home 指示条压住 ——
     即设计文档 §3.3/§4.3 描述的遮挡在当前配置下不会发生，这段不是在修某个现存 bug。

     保留是因为语义正确、零副作用：将来若给 index.html 加 viewport-fit=cover，本段会自动
     开始生效。但加 cover 是全站级变更（会让所有底部固定元素改为自行让位），需整体回归后
     由人裁决，不要顺手加。 */
  padding-right: env(safe-area-inset-right, 0);

  /* 底部同时让出:安全区 + 手机端底部导航实际高度。
     --mobile-tabbar-h 由 lay-mobile-tabbar 写入（自带底部操作条的页面置 0）；
     桌面无该变量，回落 0px，故这里对桌面仍是 no-op。
     不加这段的话，内嵌页最后 56px 会被固定底栏盖住 —— 本组件的 .main-content
     用了 margin !important，吃不到 lay-content 里那份底部留白。 */
  padding-bottom: calc(
    env(safe-area-inset-bottom, 0px) + var(--mobile-tabbar-h, 0px)
  );
  padding-left: env(safe-area-inset-left, 0);

  .frame-iframe {
    box-sizing: border-box;
    width: 100%;
    height: 100%;
    overflow: hidden;
    border: 0;
  }
}

.main-content {
  margin: 2px 0 0 !important;
}
</style>
