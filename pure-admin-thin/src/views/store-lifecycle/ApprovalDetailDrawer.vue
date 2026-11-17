<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  downloadAttachment,
  getStoreApprovalDetail,
  type ApprovalDetailTarget,
  type StoreApprovalDetail
} from "@/api/store-lifecycle";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  approvalDetailUrl,
  approvalStatusLabel,
  approvalTime,
  errorText,
  tone
} from "./shared";
const props = defineProps<{ target: ApprovalDetailTarget }>();
const emit = defineEmits<{ close: [] }>();
const detail = ref<StoreApprovalDetail>();
const error = ref("");
const loading = ref(false);
const downloading = ref("");
const downloadError = ref("");
const stateDelayed = computed(
  () =>
    ["ERROR", "STALE", "PARTIAL"].includes(
      detail.value?.source_quality || ""
    ) || !!detail.value?.sync_error_message
);
const filesIncomplete = computed(
  () =>
    ["ERROR", "PARTIAL"].includes(detail.value?.attachment_sync_status || "") ||
    !!detail.value?.attachment_error
);
let request = 0;
async function load() {
  const seq = ++request;
  detail.value = undefined;
  error.value = "";
  downloadError.value = "";
  downloading.value = "";
  loading.value = true;
  try {
    const response = await getStoreApprovalDetail(props.target);
    if (seq === request) detail.value = response;
  } catch (e) {
    if (seq === request) error.value = errorText(e);
  } finally {
    if (seq === request) loading.value = false;
  }
}
async function download(file: { id: string; name: string }) {
  if (downloading.value) return;
  const seq = request;
  downloading.value = file.id;
  downloadError.value = "";
  try {
    const blob = await downloadAttachment(file.id);
    if (seq !== request) return;
    const url = URL.createObjectURL(blob);
    try {
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = file.name;
      anchor.click();
    } finally {
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  } catch (e) {
    if (seq === request) downloadError.value = errorText(e);
  } finally {
    if (seq === request) downloading.value = "";
  }
}
watch(() => props.target, load, { immediate: true });
onBeforeUnmount(() => {
  ++request;
});
</script>
<template>
  <el-drawer
    :model-value="true"
    title="审批详情"
    class="studio-drawer"
    size="min(620px, calc(100vw - 24px))"
    append-to-body
    @close="emit('close')"
  >
    <div class="store-lifecycle sl-stack">
      <p v-if="loading" role="status">正在读取审批详情…</p>
      <NoticeBar
        v-else-if="error"
        title="暂时无法读取这张审批"
        :description="error"
        tone="warning"
      >
        <template #actions
          ><el-button class="studio-ghost" @click="load"
            >重试</el-button
          ></template
        >
      </NoticeBar>
      <template v-else-if="detail">
        <p v-if="detail.synced_at || stateDelayed" class="sl-muted">
          <template v-if="detail.synced_at"
            >状态更新于 {{ approvalTime(detail.synced_at) }}。</template
          >
          <template v-if="stateDelayed"
            >状态更新暂有延迟，当前显示已保存的记录。</template
          >
        </p>
        <dl class="sl-facts">
          <template v-if="detail.approval_name">
            <dt>审批流程</dt>
            <dd>{{ detail.approval_name }}</dd>
          </template>
          <dt>当前状态</dt>
          <dd>
            <StatusBadge :tone="tone(detail.status)">{{
              approvalStatusLabel(detail.status)
            }}</StatusBadge>
          </dd>
          <dt>发起时间</dt>
          <dd>{{ approvalTime(detail.source_started_at) }}</dd>
          <template v-if="detail.source_finished_at"
            ><dt>结束时间</dt>
            <dd>{{ approvalTime(detail.source_finished_at) }}</dd></template
          >
          <template v-for="(item, index) in detail.fields" :key="index"
            ><dt>{{ item.label }}</dt>
            <dd class="sl-prewrap">{{ item.value }}</dd></template
          >
        </dl>
        <section v-if="detail.payment_rows?.length">
          <h3>付款业务明细</h3>
          <p
            v-for="row in detail.payment_rows"
            :key="row.row_number"
            class="sl-list-row"
          >
            第 {{ row.row_number }} 行 · {{ row.site_text }} ·
            {{ row.purpose }} · 申请金额 {{ row.amount }} {{ row.currency }}
          </p>
        </section>
        <section v-if="detail.attachments?.length || filesIncomplete">
          <h3>附件</h3>
          <p v-if="filesIncomplete" class="sl-muted">
            附件暂未保存完整，可查看飞书原单。
          </p>
          <p v-if="downloadError" class="sl-error" role="alert">
            {{ downloadError }}
          </p>
          <div
            v-for="file in detail.attachments || []"
            :key="file.id"
            class="sl-list-row sl-actions"
          >
            <span class="sl-muted">{{ file.name }}</span>
            <span class="sl-muted">{{ (file.size / 1024).toFixed(1) }} KB</span>
            <el-button
              class="studio-ghost"
              :aria-label="`下载 ${file.name}`"
              :loading="downloading === file.id"
              :disabled="!!downloading && downloading !== file.id"
              @click="download(file)"
              >下载</el-button
            >
          </div>
        </section>
        <section>
          <h3>审批进度</h3>
          <p v-if="!detail.nodes.length" class="sl-muted">
            飞书暂未返回节点记录
          </p>
          <div
            v-for="(node, index) in detail.nodes"
            :key="index"
            class="sl-list-row sl-actions"
          >
            <span>{{ node.name }}</span
            ><StatusBadge :tone="tone(node.status)">{{
              approvalStatusLabel(node.status)
            }}</StatusBadge>
          </div>
        </section>
      </template>
    </div>
    <template #footer>
      <div class="sl-actions">
        <a
          v-if="approvalDetailUrl(target.code)"
          :href="approvalDetailUrl(target.code)"
          target="_blank"
          rel="noopener noreferrer"
          >查看飞书原单</a
        >
        <el-button class="studio-ghost" @click="emit('close')">关闭</el-button>
      </div>
    </template>
  </el-drawer>
</template>
