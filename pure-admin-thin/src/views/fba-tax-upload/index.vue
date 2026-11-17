<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { ElMessage, type UploadFile, type UploadFiles } from "element-plus";
import dayjs from "dayjs";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import ListRow from "@/components/portal/ListRow.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getTaxUploadMeta,
  getTaxUploadHistory,
  uploadTaxPdf,
  type TaxUploadMeta,
  type TaxUploadRecord
} from "@/api/fba-tax-upload";

defineOptions({ name: "FbaTaxUpload" });

type QueueStatus =
  | "waiting"
  | "uploading"
  | "success"
  | "failed"
  | "unknown"
  | "invalid";
interface QueueItem {
  uid: number;
  file: File;
  status: QueueStatus;
  percent: number;
  message: string;
}

const meta = ref<TaxUploadMeta>();
const accessError = ref("");
const selectedFiles = ref<UploadFiles>([]);
const queue = ref<QueueItem[]>([]);
const uploading = ref(false);
const records = ref<TaxUploadRecord[]>([]);
const historyLoading = ref(false);
const historyError = ref("");
const page = ref(1);
const total = ref(0);
const waiting = computed(() =>
  queue.value.filter(row => row.status === "waiting")
);
const failed = computed(() =>
  queue.value.filter(row => row.status === "failed")
);
const succeeded = computed(
  () => queue.value.filter(row => row.status === "success").length
);
const uncertain = computed(() =>
  queue.value.some(row => row.status === "unknown")
);
const labels: Record<QueueStatus, string> = {
  waiting: "待上传",
  uploading: "上传中",
  success: "已保存",
  failed: "失败",
  unknown: "结果待核实",
  invalid: "文件不符合要求"
};

function tone(
  status: QueueStatus | "saving"
): "neutral" | "success" | "warning" | "danger" {
  if (status === "success") return "success";
  if (status === "failed" || status === "invalid") return "danger";
  if (status === "unknown" || status === "saving") return "warning";
  return "neutral";
}

function size(bytes: number) {
  return bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} MB`
    : `${Math.ceil(bytes / 1024)} KB`;
}

function errorText(error: unknown) {
  const detail = (error as { response?: { data?: { detail?: unknown } } })
    ?.response?.data?.detail;
  return typeof detail === "string" ? detail : "服务暂不可用，请稍后重试。";
}

function addFile(file: UploadFile) {
  if (!file.raw || !meta.value) return;
  let message = "";
  if (!file.name.toLowerCase().endsWith(".pdf")) message = "仅支持 PDF 文件";
  else if (!file.raw.size) message = "文件为空";
  else if (file.raw.size > meta.value.max_file_bytes)
    message = "文件超过 20 MB";
  else if (queue.value.some(row => row.file.name === file.name))
    message = "本批次已有同名文件，请移除重复项";
  queue.value.push({
    uid: file.uid,
    file: file.raw,
    status: message ? "invalid" : "waiting",
    percent: 0,
    message
  });
}

function removeFile(uid: number) {
  queue.value = queue.value.filter(row => row.uid !== uid);
  selectedFiles.value = selectedFiles.value.filter(file => file.uid !== uid);
}

function clearQueue() {
  queue.value = [];
  selectedFiles.value = [];
}

async function loadHistory() {
  historyLoading.value = true;
  historyError.value = "";
  try {
    const result = await getTaxUploadHistory(page.value);
    records.value = result.items;
    total.value = result.total;
  } catch (error) {
    historyError.value = errorText(error);
  } finally {
    historyLoading.value = false;
  }
}

async function runUploads(rows: QueueItem[]) {
  if (uploading.value || !rows.length) return;
  uploading.value = true;
  try {
    for (const row of rows) {
      row.status = "uploading";
      row.percent = 0;
      row.message = "";
      try {
        const result = await uploadTaxPdf(row.file, percent => {
          row.percent = percent;
        });
        const saved = result.results[0];
        row.status = saved.status === "saving" ? "unknown" : saved.status;
        row.message = saved.message;
        if (row.status === "unknown") break;
      } catch (error) {
        const status = (error as { response?: { status?: number } })?.response
          ?.status;
        // 超时、断网、5xx 可能发生在 NAS 写完之后，不能直接当作失败重发。
        row.status = status && status < 500 ? "failed" : "unknown";
        row.message =
          row.status === "unknown"
            ? "连接中断或服务异常，保存结果待核实。请先查看上传记录及 NAS 文件。"
            : errorText(error);
        break;
      }
    }
  } finally {
    uploading.value = false;
    page.value = 1;
    await loadHistory();
  }
}

onBeforeRouteLeave(() => {
  if (!uploading.value) return true;
  ElMessage.info("正在上传，请等待本批次处理完再离开。");
  return false;
});

onMounted(async () => {
  try {
    meta.value = await getTaxUploadMeta();
    await loadHistory();
  } catch (error) {
    accessError.value = errorText(error);
  }
});
</script>

<template>
  <div class="tax-upload-page">
    <PageHeader
      title="FBA 税金单上传"
      subtitle="批量归档 PDF，保留原文件名，同名文件不覆盖"
      icon="ri/file-pdf-line"
    />
    <NoticeBar
      v-if="accessError"
      tone="danger"
      title="暂时无法使用上传工具"
      :description="accessError"
    />
    <template v-else-if="meta">
      <SectionCard
        title="选择税金单"
        :subtitle="`保存位置：${meta.destination}`"
        variant="strong"
      >
        <el-upload
          v-model:file-list="selectedFiles"
          drag
          multiple
          accept=".pdf,application/pdf"
          :auto-upload="false"
          :show-file-list="false"
          :disabled="uploading"
          :limit="meta.max_files"
          :on-change="addFile"
          :on-exceed="
            () => ElMessage.warning('每批最多 100 个文件，请分批上传。')
          "
        >
          <IconifyIconOffline icon="ri/file-upload-line" class="drop-icon" />
          <p class="drop-title">将 PDF 拖到这里，或点击选择文件</p>
          <p class="muted">
            每批最多 {{ meta.max_files }} 个 · 单文件最多 20 MB
          </p>
        </el-upload>

        <div class="queue-summary">
          <span>已选择 {{ queue.length }} 个，已保存 {{ succeeded }} 个</span>
          <el-button
            v-if="queue.length"
            class="studio-ghost"
            :disabled="uploading"
            @click="clearQueue"
          >
            清空列表
          </el-button>
        </div>
        <NoticeBar
          v-if="uncertain"
          tone="warning"
          title="有文件的保存结果待核实"
          description="请刷新下方上传记录并核对 NAS 文件。处理中记录也可能是服务中断，核实前不要重复上传。"
        />
        <div v-if="queue.length" class="upload-queue">
          <ListRow
            v-for="row in queue"
            :key="row.uid"
            :title="row.file.name"
            :meta="size(row.file.size)"
          >
            <template #trailing>
              <StatusBadge :tone="tone(row.status)">{{
                labels[row.status]
              }}</StatusBadge>
              <el-button
                v-if="row.status === 'failed'"
                text
                :disabled="uploading"
                @click="runUploads([row])"
                >重试</el-button
              >
              <el-button text :disabled="uploading" @click="removeFile(row.uid)"
                >移除</el-button
              >
            </template>
            <div
              v-if="row.status === 'uploading'"
              class="transfer-progress"
              aria-live="polite"
            >
              <el-progress :percentage="row.percent" :stroke-width="6" />
              <span class="muted">{{
                row.percent === 100
                  ? "文件已传至服务器，正在校验并保存到 NAS…"
                  : "正在上传至服务器…"
              }}</span>
            </div>
            <p
              v-if="row.message"
              class="result-message"
              :class="{
                'is-error': row.status === 'failed' || row.status === 'invalid'
              }"
            >
              {{ row.message }}
            </p>
          </ListRow>
        </div>
        <EmptyState
          v-else
          size="compact"
          title="尚未选择文件"
          description="可以一次选择多个 PDF，点击开始上传后逐个保存。"
        />
        <template #footer>
          <div class="upload-actions">
            <span class="muted">{{
              uploading
                ? "正在处理，请保持页面打开"
                : "仅保存文件，不解析税额或修改 PDF 内容"
            }}</span>
            <div class="buttons">
              <el-button
                v-if="failed.length"
                class="studio-ghost"
                :disabled="uploading"
                @click="runUploads(failed)"
              >
                重试失败项（{{ failed.length }}）
              </el-button>
              <el-button
                class="studio-primary"
                :disabled="uploading || !waiting.length"
                @click="runUploads(waiting)"
              >
                {{ uploading ? "上传中…" : `开始上传（${waiting.length}）` }}
              </el-button>
            </div>
          </div>
        </template>
      </SectionCard>

      <SectionCard
        title="上传记录"
        subtitle="员工查看自己的记录，管理员查看全部记录"
        flush
      >
        <template #extra>
          <el-button
            class="studio-ghost"
            :disabled="historyLoading"
            @click="loadHistory"
            >刷新记录</el-button
          >
        </template>
        <NoticeBar
          v-if="historyError"
          tone="danger"
          title="上传记录加载失败"
          :description="historyError"
        />
        <div
          v-else
          v-loading="historyLoading"
          class="history-list"
          :inert="historyLoading"
        >
          <ListRow
            v-for="record in records"
            :key="record.id"
            :title="record.filename"
            :meta="`${record.uploader} · ${dayjs(record.created_at).format('YYYY-MM-DD HH:mm:ss')} · ${size(record.size_bytes)}`"
          >
            <template #trailing>
              <StatusBadge :tone="tone(record.status)">{{
                record.status === "saving"
                  ? "处理中／待核实"
                  : labels[record.status]
              }}</StatusBadge>
            </template>
            <p class="result-message">{{ record.message }}</p>
          </ListRow>
          <EmptyState
            v-if="!records.length"
            size="compact"
            title="暂无上传记录"
            description="提交文件后，这里会记录上传人、时间和保存结果。"
          />
        </div>
        <template v-if="total" #footer>
          <el-pagination
            v-model:current-page="page"
            :page-size="20"
            :total="total"
            :disabled="historyLoading"
            layout="prev, pager, next"
            @current-change="loadHistory"
          />
        </template>
      </SectionCard>
    </template>
    <SectionCard v-else><p class="muted">正在加载上传工具…</p></SectionCard>
  </div>
</template>

<style scoped lang="scss">
.tax-upload-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
  padding: 20px;
  font-size: var(--text-base);
  color: var(--ink-body);
}

.drop-icon {
  display: inline-flex;
  font-size: var(--text-xl);
  color: var(--ink-muted);
}

.drop-title {
  margin: 8px 0;
  font-size: var(--text-md);
  color: var(--ink-strong);
}

.muted {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.queue-summary,
.upload-actions,
.buttons {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  justify-content: space-between;
}

.queue-summary {
  margin: 16px 0 8px;
}

.upload-queue {
  max-height: 440px;
  overflow: auto;
}

.result-message {
  margin: 6px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.is-error {
  color: var(--danger-ink);
}

.transfer-progress {
  max-width: 480px;
  margin-top: 8px;
}

.history-list {
  padding: 8px 16px;
}

:deep(.el-upload),
:deep(.el-upload-dragger) {
  width: 100%;
}

:deep(.el-upload-dragger) {
  padding: 24px 16px;
  background: var(--surface-panel);
  border-color: var(--line-strong);
  border-radius: var(--radius-control);
}

:deep(.prow-title),
:deep(.prow-meta) {
  overflow-wrap: anywhere;
  white-space: normal;
}

:deep(.el-progress__text) {
  font-size: var(--text-reading) !important;
  color: var(--ink-muted);
}

@media (width <= 640px) {
  .tax-upload-page {
    padding: 12px;
  }

  :deep(.portal-row) {
    flex-wrap: wrap;
  }

  :deep(.prow-main) {
    flex-basis: 100%;
  }

  :deep(.prow-trail) {
    margin-left: auto;
  }

  .upload-actions,
  .buttons {
    align-items: stretch;
    width: 100%;
  }
}
</style>
