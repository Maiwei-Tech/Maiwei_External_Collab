<!--
  BulkImportButton · 通用批量导入按钮

  使用方式:
    <BulkImportButton
      label="批量分发账号"
      variant="ghost"
      template-url="/api/admin/employee-accounts/import-template"
      import-url="/api/admin/employee-accounts/bulk-import"
      template-filename="账号分发模板.xlsx"
      @success="refresh"
    />

  - 主按钮点击 → 展开 popover(下载模板 / 选择文件上传 两动作)
  - 上传走 fetch + FormData + 鉴权 header(参考 loadImageBlob 范式)
  - 结果以 dialog 展示:成功 = 计数,失败 = 错误行号表格
  - 全部回滚语义靠后端保证;前端不做部分成功 UI

  共享开发依据见 PROJECT_DOCUMENTATION.md 与 docs/modules/；个人计划文件不作为团队依赖。
-->
<script setup lang="ts">
import { ref } from "vue";
import { ElPopover, ElDialog, ElMessage } from "element-plus";
import { getToken, formatToken } from "@/utils/auth";

interface ErrorRow {
  row: number;
  field?: string;
  value?: any;
  error: string;
}

const props = withDefaults(
  defineProps<{
    label: string;
    templateUrl: string;
    importUrl: string;
    templateFilename: string;
    variant?: "primary" | "ghost" | "link";
  }>(),
  { variant: "ghost" }
);

const emit = defineEmits<{
  (e: "success"): void;
}>();

const showPanel = ref(false);
const downloading = ref(false);
const uploading = ref(false);
const fileInputRef = ref<HTMLInputElement | null>(null);

const resultVisible = ref(false);
const resultSuccess = ref(true);
const resultInserted = ref(0);
const resultErrors = ref<ErrorRow[]>([]);

function authHeaders(): Record<string, string> {
  const token = getToken();
  const h: Record<string, string> = {};
  if (token?.accessToken) h.Authorization = formatToken(token.accessToken);
  return h;
}

async function onDownload() {
  if (downloading.value) return;
  downloading.value = true;
  try {
    const resp = await fetch(props.templateUrl, { headers: authHeaders() });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = props.templateFilename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showPanel.value = false;
  } catch (e: any) {
    ElMessage.error(`下载模板失败: ${e?.message || e}`);
  } finally {
    downloading.value = false;
  }
}

function onSelectFile() {
  fileInputRef.value?.click();
}

async function onFileChange(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  uploading.value = true;
  try {
    const fd = new FormData();
    fd.append("file", file);
    const resp = await fetch(props.importUrl, {
      method: "POST",
      headers: authHeaders(),
      body: fd
    });
    let data: any = null;
    try {
      data = await resp.json();
    } catch {
      // 后端返非 JSON(比如 nginx 502 HTML)— 兜底
      data = { ok: false, detail: `HTTP ${resp.status}` };
    }
    showPanel.value = false;

    if (resp.ok && data?.ok) {
      resultSuccess.value = true;
      resultInserted.value = data.inserted || 0;
      resultErrors.value = [];
    } else {
      resultSuccess.value = false;
      const errs = Array.isArray(data?.errors) ? data.errors : [];
      if (errs.length === 0) {
        resultErrors.value = [
          {
            row: 0,
            error:
              data?.detail || data?.message || `请求失败 HTTP ${resp.status}`
          }
        ];
      } else {
        resultErrors.value = errs;
      }
    }
    resultVisible.value = true;
  } catch (e: any) {
    ElMessage.error(`上传失败: ${e?.message || e}`);
  } finally {
    uploading.value = false;
    input.value = ""; // 清空 input 允许重选同一文件
  }
}

function onCloseResult() {
  resultVisible.value = false;
  if (resultSuccess.value) emit("success");
}
</script>

<template>
  <span class="bulk-import-wrap">
    <el-popover
      v-model:visible="showPanel"
      :width="200"
      placement="bottom-start"
      trigger="click"
      :show-arrow="false"
      :teleported="true"
      popper-class="bib-popover"
    >
      <template #reference>
        <button type="button" class="bib-btn" :class="`bib-btn-${variant}`">
          <IconifyIconOffline icon="ri/upload-2-line" />
          <span>{{ label }}</span>
        </button>
      </template>
      <div class="bib-panel">
        <button
          type="button"
          class="bib-action"
          :disabled="downloading"
          @click="onDownload"
        >
          <IconifyIconOffline icon="ri/download-2-line" />
          <span>下载模板</span>
        </button>
        <button
          type="button"
          class="bib-action"
          :disabled="uploading"
          @click="onSelectFile"
        >
          <IconifyIconOffline icon="ri/file-upload-line" />
          <span>选择文件上传</span>
        </button>
      </div>
    </el-popover>

    <input
      ref="fileInputRef"
      type="file"
      accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
      hidden
      @change="onFileChange"
    />

    <el-dialog
      v-model="resultVisible"
      :title="resultSuccess ? '导入成功' : '导入失败 — 整批未入库'"
      width="600"
      :close-on-click-modal="false"
      append-to-body
    >
      <div v-if="resultSuccess" class="bib-result-ok">
        <IconifyIconOffline icon="ri/check-line" class="bib-ok-icon" />
        <p>
          已成功导入 <b class="mono">{{ resultInserted }}</b> 条记录。
        </p>
      </div>
      <div v-else class="bib-result-fail">
        <p class="bib-fail-head">请修正以下错误后重新上传:</p>
        <div class="bib-err-table-wrap">
          <table class="bib-err-table">
            <thead>
              <tr>
                <th style="width: 60px">行号</th>
                <th style="width: 100px">字段</th>
                <th style="width: 140px">原值</th>
                <th>错误</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(e, i) in resultErrors" :key="i">
                <td class="mono">{{ e.row || "—" }}</td>
                <td>{{ e.field || "—" }}</td>
                <td class="mono bib-err-val">{{ e.value ?? "—" }}</td>
                <td>{{ e.error }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <template #footer>
        <button
          type="button"
          class="bib-btn bib-btn-ghost"
          @click="onCloseResult"
        >
          关闭
        </button>
      </template>
    </el-dialog>
  </span>
</template>

<style scoped lang="scss">
.bulk-import-wrap {
  display: inline-block;
}

.bib-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  padding: 7px 14px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: all 0.12s ease;
  white-space: nowrap;
  :deep(svg) {
    width: 14px;
    height: 14px;
    flex-shrink: 0;
  }
}
.bib-btn-primary {
  background: var(--brand-600);
  color: #fff;
  border: 1px solid var(--brand-600);
  &:hover {
    filter: brightness(1.06);
  }
}
.bib-btn-ghost {
  background: transparent;
  border: 1px solid var(--line);
  color: var(--ink-strong);
  &:hover {
    border-color: var(--brand-600);
    color: var(--brand-600);
  }
}
.bib-btn-link {
  background: transparent;
  border: 1px solid transparent;
  color: var(--ink-muted);
  padding: 7px 8px;
  &:hover {
    color: var(--brand-600);
  }
}

.bib-panel {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: -4px;
}
.bib-action {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 12px;
  font-size: 13px;
  color: var(--ink-strong);
  background: transparent;
  border: 0;
  border-radius: var(--radius-sm);
  cursor: pointer;
  text-align: left;
  width: 100%;
  :deep(svg) {
    width: 14px;
    height: 14px;
    color: var(--ink-muted);
    flex-shrink: 0;
  }
  &:hover {
    background: color-mix(in srgb, var(--brand-600) 6%, transparent);
    color: var(--brand-600);
    :deep(svg) {
      color: var(--brand-600);
    }
  }
  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
}

/* 结果 dialog */
.bib-result-ok {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 16px 8px;
  font-size: 14px;
  color: var(--ink-strong);
  .bib-ok-icon :deep(svg) {
    width: 28px;
    height: 28px;
    color: var(--brand-600);
  }
}
.bib-result-fail {
  .bib-fail-head {
    margin: 0 0 12px;
    padding: 9px 12px;
    background: color-mix(in srgb, var(--danger) 6%, transparent);
    border-left: 3px solid var(--danger);
    border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
    font-size: 13.5px;
    color: var(--ink-strong);
  }
  .bib-err-table-wrap {
    max-height: 340px;
    overflow-y: auto;
    border: 1px solid var(--line);
    border-radius: var(--radius-sm);
  }
  .bib-err-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
    th,
    td {
      padding: 8px 12px;
      border-bottom: 1px solid var(--line);
      text-align: left;
      vertical-align: top;
    }
    thead th {
      position: sticky;
      top: 0;
      background: var(--surface-base);
      font-weight: 600;
      color: var(--ink-muted);
      font-size: 11.5px;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }
    tbody tr:last-child td {
      border-bottom: 0;
    }
    .bib-err-val {
      max-width: 140px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
  }
}
</style>

<style lang="scss">
/* popper-class 不能在 scoped 里命中,放全局 */
.bib-popover {
  --el-popover-padding: 6px;
  min-width: 200px;
  font-family: var(--font-sans);
}
</style>
