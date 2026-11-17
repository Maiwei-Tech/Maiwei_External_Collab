<script setup lang="ts">
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import {
  computed,
  nextTick,
  onMounted,
  onBeforeUnmount,
  ref,
  watch
} from "vue";
import { safeProductImageUrl } from "./images";

defineOptions({ name: "StockProductThumbnail" });
const props = defineProps<{
  url?: string | null;
  sku: string;
  name?: string;
}>();
const original = computed(() => safeProductImageUrl(props.url));
const element = ref<HTMLElement>();
const visible = ref(false);
const localProductImage = usePublicImageDisplay(() => visible.value ? [original.value] : []);
const source = computed(() => localProductImage(original.value, true));
const failed = ref(false);
const loaded = ref(false);
let observer: IntersectionObserver | undefined;
let mounted = false;

function observe() {
  observer?.disconnect();
  if (!original.value || !element.value) return;
  if (typeof IntersectionObserver === "undefined") {
    visible.value = true;
    return;
  }
  observer = new IntersectionObserver(
    entries => {
      if (entries.some(entry => entry.isIntersecting)) {
        visible.value = true;
        observer?.disconnect();
      }
    },
    { rootMargin: "200px" }
  );
  observer.observe(element.value);
}
watch(original, async () => {
  visible.value = false;
  failed.value = false;
  loaded.value = false;
  if (mounted) {
    await nextTick();
    observe();
  }
});
onMounted(() => {
  mounted = true;
  observe();
});
onBeforeUnmount(() => {
  mounted = false;
  observer?.disconnect();
});
</script>

<template>
  <div
    ref="element"
    class="sc-thumbnail"
    role="img"
    :aria-label="`${sku} ${failed ? '图片加载失败' : loaded ? '商品图片' : source ? '商品图片加载中' : '暂无商品图片'}`"
    :title="
      failed
        ? '图片加载失败'
        : loaded
          ? name || sku
          : source
            ? '商品图片加载中'
            : '暂无商品图片'
    "
  >
    <img
      v-if="source && visible && !failed"
      :src="source"
      :alt="name || sku"
      width="48"
      height="48"
      loading="lazy"
      decoding="async"
      referrerpolicy="no-referrer"
      @load="loaded = true"
      @error="failed = true"
    />
    <span v-if="!loaded || failed">{{
      failed ? "无图" : source ? "加载中" : "暂无图"
    }}</span>
  </div>
</template>

<style scoped lang="scss">
.sc-thumbnail {
  position: relative;
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  padding: 0;
  overflow: hidden;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: var(--radius-control);

  img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
    background: var(--surface-panel);
  }

  span {
    position: relative;
    background: var(--surface-sunken);
  }
}
</style>
