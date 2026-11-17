<script setup lang="ts">
import {
  computed,
  ref,
  watch,
  onBeforeUnmount,
  onActivated,
  onDeactivated
} from "vue";
import { ElMessage } from "element-plus";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  getInvoiceMaterials,
  resumeInvoiceMaterials,
  type MaterialRequest
} from "@/api/fba-invoice";

const props = defineProps<{ invoiceId: number; updatedAt?: string | null }>();
const emit = defineEmits<{ resumed: [] }>();
const request = ref<MaterialRequest | null>(null);
const error = ref("");
const busy = ref(false);
const page = ref(1);
let sequence = 0;
let active = true;
let timer: ReturnType<typeof setTimeout> | undefined;
const issues = computed(() =>
  (request.value?.issues ?? []).slice((page.value - 1) * 10, page.value * 10)
);
const canResume = computed(() =>
  ["WAITING_DATA", "SOURCE_FAILED"].includes(request.value?.status ?? "")
);
const labels: Record<string, string> = {
  PENDING: "等待通知",
  SENDING: "通知处理中",
  SENT: "卡片已更新",
  UNKNOWN: "发送结果待核实",
  FAILED: "通知失败"
};
function message(e: any) {
  return e?.response?.data?.detail || "资料状态读取失败，请刷新后重试";
}
async function load() {
  if (!active) return;
  clearTimeout(timer);
  const seq = ++sequence;
  try {
    const result = await getInvoiceMaterials(props.invoiceId);
    if (seq !== sequence) return;
    if (result.request?.id !== request.value?.id) page.value = 1;
    request.value = result.request;
    error.value = "";
  } catch (e) {
    if (seq === sequence) error.value = message(e);
  } finally {
    if (
      active &&
      seq === sequence &&
      request.value &&
      (["WAITING_DATA", "SOURCE_FAILED", "QUEUED", "DISPATCHED"].includes(
        request.value.status
      ) ||
        ["PENDING", "SENDING"].includes(request.value.notificationState))
    )
      timer = setTimeout(load, 5000);
  }
}
async function resume() {
  busy.value = true;
  try {
    const result = await resumeInvoiceMaterials(props.invoiceId);
    ElMessage.success(result.note);
    await load();
    emit("resumed");
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    busy.value = false;
  }
}
watch(() => [props.invoiceId, props.updatedAt], load, { immediate: true });
onDeactivated(() => {
  active = false;
  sequence++;
  clearTimeout(timer);
});
onActivated(() => {
  if (!active) {
    active = true;
    void load();
  }
});
onBeforeUnmount(() => {
  active = false;
  sequence++;
  clearTimeout(timer);
});
</script>

<template>
  <div v-if="error || request" class="materials-panel">
    <NoticeBar
      v-if="error"
      tone="danger"
      title="无法读取资料状态"
      :description="error"
    >
      <template #actions
        ><el-button class="studio-ghost" @click="load"
          >重新读取</el-button
        ></template
      >
    </NoticeBar>
    <template v-if="request">
      <p class="materials-meta">
        在线表：{{ request.source.sheet_title || "产品资料" }} · 版本
        {{ request.source.revision ?? "—" }} · 第 {{ request.attempt }} 次检查
      </p>
      <NoticeBar
        v-if="canResume"
        tone="warning"
        :title="
          request.status === 'WAITING_DATA'
            ? '等待补齐产品资料'
            : '发票恢复未完成'
        "
        :description="
          request.sourceError ||
          '请补齐在线表中的首条匹配记录，再重新检查并生成发票。'
        "
      >
        <template #actions
          ><el-button class="studio-primary" :loading="busy" @click="resume"
            >已补齐，重新检查</el-button
          ></template
        >
      </NoticeBar>
      <p v-else-if="['QUEUED', 'DISPATCHED'].includes(request.status)">
        已提交重新检查，结果会自动更新。
      </p>
      <template
        v-if="request.status === 'WAITING_DATA' && request.issues.length"
      >
        <p class="materials-meta materials-scroll-hint">
          向右滑动可查看完整缺项和在线位置。
        </p>
        <el-table class="studio-table" :data="issues">
          <el-table-column prop="sku" label="SKU" min-width="160" />
          <el-table-column prop="label" label="资料字段" width="130" />
          <el-table-column
            prop="reason"
            label="需要补充或修正"
            min-width="220"
          />
          <el-table-column label="在线位置" width="130">
            <template #default="{ row }"
              ><a
                v-if="row.url"
                :href="row.url"
                target="_blank"
                rel="noopener noreferrer"
                >{{ row.cell || "打开资料表" }}</a
              ></template
            >
          </el-table-column>
        </el-table>
        <el-pagination
          v-model:current-page="page"
          :page-size="10"
          :total="request.issues.length"
          layout="total, prev, pager, next"
        />
      </template>
      <p v-if="labels[request.notificationState]" class="materials-meta">
        {{ labels[request.notificationState]
        }}<template v-if="request.notificationError">
          · {{ request.notificationError }}</template
        >
      </p>
    </template>
  </div>
</template>

<style scoped>
.materials-panel {
  display: grid;
  gap: 12px;
  font-size: var(--text-reading);
}
.materials-meta {
  color: var(--ink-muted);
  margin: 0;
}
a {
  color: var(--brand-ink);
}
.materials-scroll-hint {
  display: none;
}
@media (max-width: 640px) {
  .materials-scroll-hint {
    display: block;
  }
}
</style>
