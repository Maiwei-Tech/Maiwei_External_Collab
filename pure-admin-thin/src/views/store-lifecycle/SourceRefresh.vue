<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import {
  requestSourceRefresh,
  getSourceRefresh,
  type SourceRefreshJob
} from "@/api/store-lifecycle";
import { dateText, errorText, label } from "./shared";
const props = defineProps<{
  shopId: string;
  source:
    | "summary"
    | "sales"
    | "sp_ads"
    | "sb_ads"
    | "sd_ads"
    | "events"
    | "details"
    | "operating_expenses"
    | "listing_catalog"
    | "inventory_history"
    | "listing_history";
  first?: string;
  last?: string;
  caption?: string;
}>();
const emit = defineEmits<{ completed: [] }>();
const busy = ref(false);
const error = ref("");
const job = ref<SourceRefreshJob>();
const storageKey = () =>
  `store-lifecycle-refresh:${props.shopId}:${props.source}`;
function savedJob() {
  try {
    return sessionStorage.getItem(storageKey());
  } catch {
    return null;
  }
}
function remember(id: string | null) {
  try {
    if (id) sessionStorage.setItem(storageKey(), id);
    else sessionStorage.removeItem(storageKey());
  } catch {
    /* The server remains authoritative when browser storage is unavailable. */
  }
}
const segments = computed(() =>
  Array.isArray(job.value?.result?.completed_segments)
    ? (job.value.result.completed_segments as {
        from: string;
        to: string;
        status: string;
      }[])
    : []
);
let timer: ReturnType<typeof setTimeout> | undefined;
let sequence = 0;
const names = {
  summary: "经营摘要",
  sales: "销量来源",
  sp_ads: "SP广告来源",
  sb_ads: "品牌推广（SB）日报",
  sd_ads: "展示型推广（SD）日报",
  events: "经营事件",
  details: "库存与财务明细",
  operating_expenses: "所选期间费用",
  listing_catalog: "商品链接目录",
  inventory_history: "所选期间库存观察",
  listing_history: "所选期间链接操作"
};
async function poll(id: string, seq: number) {
  try {
    const result = await getSourceRefresh(id);
    if (seq !== sequence) return;
    job.value = result;
    if (["QUEUED", "RUNNING"].includes(result.status))
      timer = setTimeout(() => poll(id, seq), 5000);
    else {
      busy.value = false;
      remember(null);
      emit("completed");
    }
  } catch (e) {
    if (seq === sequence) {
      busy.value = false;
      error.value = errorText(e);
    }
  }
}
async function refresh() {
  if (busy.value) return;
  const seq = ++sequence;
  error.value = "";
  busy.value = true;
  try {
    const result = await requestSourceRefresh(props.shopId, {
      source: props.source,
      first: props.first,
      last: props.last
    });
    if (seq !== sequence) return;
    job.value = result;
    remember(result.id);
    await poll(result.id, seq);
  } catch (e) {
    if (seq === sequence) {
      error.value = errorText(e);
      busy.value = false;
    }
  }
}
watch(
  () => [props.shopId, props.source, props.first, props.last],
  () => {
    ++sequence;
    clearTimeout(timer);
    job.value = undefined;
    error.value = "";
    busy.value = false;
    const id = savedJob();
    if (id) {
      busy.value = true;
      void poll(id, sequence);
    }
  },
  { immediate: true }
);
onUnmounted(() => {
  ++sequence;
  clearTimeout(timer);
});
</script>
<template>
  <div class="sl-source-refresh">
    <el-button class="studio-ghost" :loading="busy" @click="refresh"
      >{{ caption || `同步${names[source]}` }}</el-button
    ><span v-if="job" class="sl-muted"
      >{{
        {
          QUEUED: "已排队",
          RUNNING: "正在同步",
          SUCCEEDED: "同步完成",
          SUCCESS: "同步完成",
          FAILED: "同步失败",
          ERROR: "同步失败",
          PARTIAL: "部分数据已同步"
        }[job.status] || job.status
      }}<template v-if="job.finished_at">
        · {{ dateText(job.finished_at) }}</template
      ></span
    >
    <span v-if="job?.first && job?.last" class="sl-muted">
      本次范围 {{ job.first }} 至 {{ job.last }}
    </span>
    <span v-if="segments.length" class="sl-muted">
      已处理 {{ segments.length }} 段（{{ segments[0].from }} 至
      {{ segments[segments.length - 1].to }}）
    </span>
    <p v-if="job?.result?.error_code" class="sl-error" role="alert">
      {{
        label(String(job.result.error_code))
      }}。已取得的数据会保留，可稍后重新同步。
    </p>
    <p v-if="error" class="sl-error" role="alert">{{ error }}</p>
  </div>
</template>
<style scoped lang="scss">
.sl-source-refresh {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.sl-source-refresh p {
  margin: 0;
}
</style>
