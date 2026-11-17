<script setup lang="ts">
import "./clearance-ui.scss";
import { onMounted, onBeforeUnmount, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import { http } from "@/utils/http";
import { createRequestId } from "@/utils/requestId";
import { clearanceError } from "@/api/procurement-clearance";
import { saveDownloadedFile } from "./download-feedback";
const base = "/api/procurement-clearance/daily-resources";
const scopes = [
  { key: "multi", name: "多平台", rule: "Temu、Shein" },
  { key: "amazon", name: "亚马逊", rule: "精品仓、演示业务组07、澳洲仓" }
];
const data = ref<any>({ sources: {}, reminders: [] });
const busy = ref(false),
  error = ref(""),
  reminderOpen = ref(false),
  warning = ref("");
const targets = ref<any[]>([]),
  selected = ref<any[]>([]),
  request = ref<any>();
const inputs: Record<string, HTMLInputElement> = {};
let timer: ReturnType<typeof setInterval> | undefined;
function stopPolling() {
  if (timer) clearInterval(timer);
  timer = undefined;
}
const time = (value?: string) =>
  value
    ? new Date(value).toLocaleString("zh-CN", { hour12: false })
    : "尚未上传";
const labels: Record<string, string> = {
  pending: "等待发送",
  sending: "发送中",
  sent: "已发送",
  failed: "发送失败",
  unknown: "结果待核实",
  skipped: "无需发送"
};
async function load() {
  error.value = "";
  try {
    data.value = await http.request<any>("get", base);
  } catch (e) {
    error.value = clearanceError(e);
  }
}
async function upload(scope: string, event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  if (file.size > 100 * 1024 * 1024) {
    ElMessage.warning("均价文件不能超过100MB");
    input.value = "";
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    const body = new FormData();
    body.append("file", file);
    body.append("version", data.value.sources[scope]?.version || "");
    await http.request("post", `${base}/prices/${scope}`, {
      data: body,
      headers: { "Content-Type": undefined },
      timeout: 180000
    });
    await load();
    ElMessage.success("均价文件已更新，下次完整库存下载使用当前版本");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
    input.value = "";
  }
}
async function download(scope: string) {
  busy.value = true;
  try {
    const blob = await http.request<Blob>("get", `${base}/prices/${scope}`, {
      responseType: "blob"
    });
    await saveDownloadedFile(blob, data.value.sources[scope].name);
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function previewReminders() {
  reminderOpen.value = true;
  busy.value = true;
  error.value = "";
  selected.value = [];
  request.value = undefined;
  try {
    const result = await http.request<any>("get", `${base}/reminders`);
    targets.value = result.items;
    warning.value = result.warning;
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function poll(id: string) {
  try {
    request.value = await http.request<any>("get", `${base}/reminders/${id}`);
    if (
      Object.values(request.value.recipients).every(
        (r: any) => !["pending", "sending"].includes(r.status)
      )
    ) {
      if (timer) clearInterval(timer);
      timer = undefined;
      await load();
    }
  } catch (e) {
    error.value = clearanceError(e);
    if (timer) clearInterval(timer);
    timer = undefined;
  }
}
async function send() {
  if (!selected.value.length || busy.value) return;
  try {
    await ElMessageBox.confirm(
      `将通过门户站内消息和雅典娜飞书提醒 ${selected.value.map(r => r.name).join("、")} 填写日常库存方案，是否发送？`,
      "确认发送提醒",
      {
        confirmButtonText: "发送提醒",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    const id = createRequestId();
    await http.request("post", `${base}/reminders`, {
      data: {
        requestId: id,
        items: selected.value.map(({ id, fingerprint }) => ({
          id,
          fingerprint
        }))
      }
    });
    ElMessage.success("提醒请求已记录，正在获取发送结果");
    await poll(id);
    if (
      !request.value ||
      Object.values(request.value.recipients).some((r: any) =>
        ["pending", "sending"].includes(r.status)
      )
    )
      timer = setInterval(() => void poll(id), 3000);
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
onMounted(load);
onBeforeUnmount(() => {
  if (timer) clearInterval(timer);
});
defineExpose({ previewReminders });
</script>
<template>
  <SectionCard
    title="日常方案提醒与均价文件"
    subtitle="无需新增流程；下载清仓文件或总库存文件时合并最新均价与方案，已发起审批保留原版本。"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="data.setupRequired"
      title="当前可查看已有文件。文件更新与提醒尚未启用，请联系管理员完成服务更新。"
      type="warning"
      :closable="false"
    />
    <div class="resource-toolbar">
      <el-button
        class="studio-primary"
        :disabled="busy || !!error || data.setupRequired"
        @click="previewReminders"
        >提醒填写</el-button
      ><el-button class="studio-ghost" :disabled="busy" @click="load"
        >刷新文件状态</el-button
      ><span
        >成品匹配“产品均价”，子体匹配“子体均价”；未匹配保持空白，人工修正优先。</span
      >
    </div>
    <div class="resource-grid">
      <article v-for="scope in scopes" :key="scope.key" class="resource-source">
        <strong>{{ scope.name }}均价文件</strong>
        <p>{{ scope.rule }}</p>
        <p>当前文件：{{ data.sources[scope.key]?.name || "尚未上传" }}</p>
        <p>上传时间：{{ time(data.sources[scope.key]?.uploadedAt) }}</p>
        <el-alert
          v-if="
            data.sources[scope.key]?.legacySource &&
            !data.sources[scope.key]?.downloadAvailable
          "
          title="历史原文件缺失，请更新文件；未匹配价格保持空白。"
          type="warning"
          :closable="false"
        />
        <div class="resource-toolbar">
          <el-button
            class="studio-ghost"
            :disabled="busy || !!error || data.setupRequired"
            :loading="busy"
            @click="inputs[scope.key]?.click()"
            >{{
              data.sources[scope.key]?.name ? "更新文件" : "上传文件"
            }}</el-button
          >
          <el-button
            v-if="data.sources[scope.key]?.name"
            class="studio-ghost"
            :disabled="busy"
            @click="download(scope.key)"
            >下载当前原文件</el-button
          >
          <input
            :ref="
              el => {
                if (el) inputs[scope.key] = el as HTMLInputElement;
              }
            "
            type="file"
            accept=".xlsx"
            hidden
            @change="upload(scope.key, $event)"
          />
        </div>
      </article>
    </div>
    <details v-if="data.reminders?.length" class="clearance-disclosure">
      <summary>最近提醒记录（{{ data.reminders.length }}）</summary>
      <div v-for="entry in data.reminders" :key="entry.id">
        <p>
          {{ time(entry.at) }} ·
          {{
            entry.recipients
              .map(
                r =>
                  `${r.name}：站内${r.portalStatus === "sent" ? "已发送" : "暂无发送记录"}，飞书${labels[r.status] || r.status}`
              )
              .join("；")
          }}
        </p>
      </div>
    </details>
  </SectionCard>
  <el-dialog
    v-model="reminderOpen"
    title="提醒填写 · 站内消息与雅典娜飞书"
    width="min(900px,94vw)"
    class="clearance-dialog"
    :close-on-click-modal="false"
    @closed="stopPolling"
  >
    <el-alert
      title="仅提醒当前超120天库存中尚未填写方案的人员，不创建采购流程。"
      type="info"
      :closable="false"
    />
    <el-alert
      v-if="error || warning"
      :title="error || warning"
      type="warning"
      :closable="false"
    />
    <el-table
      v-if="!request"
      :data="targets"
      class="studio-table clearance-data-table"
      max-height="420"
      @selection-change="selected = $event"
    >
      <el-table-column
        type="selection"
        :selectable="row => row.eligible && !busy"
        width="48"
      />
      <el-table-column
        prop="name"
        label="填写人"
        min-width="130"
      /><el-table-column prop="rows" label="未填写商品数" min-width="120" />
      <el-table-column label="最近提醒" min-width="180"
        ><template #default="{ row }">{{
          row.lastSentAt ? time(row.lastSentAt) : "尚未提醒"
        }}</template></el-table-column
      >
      <el-table-column prop="note" label="状态说明" min-width="200" />
    </el-table>
    <el-table
      v-else
      :data="Object.values(request.recipients)"
      class="studio-table clearance-data-table"
      ><el-table-column prop="name" label="填写人" /><el-table-column
        label="飞书状态"
        ><template #default="{ row }">{{
          labels[row.status] || row.status
        }}</template></el-table-column
      ><el-table-column label="站内消息"
        ><template #default="{ row }">{{
          row.portalStatus === "sent"
            ? "已发送"
            : row.status === "skipped"
              ? "无需发送"
              : "尚未发送"
        }}</template></el-table-column
      ><el-table-column prop="note" label="说明"
    /></el-table>
    <template #footer
      ><el-button
        class="studio-ghost"
        :disabled="busy"
        @click="reminderOpen = false"
        >关闭</el-button
      ><el-button
        v-if="!request"
        class="studio-primary"
        :disabled="busy || !!warning || !selected.length"
        @click="send"
        >发送所选提醒（{{ selected.length }}）</el-button
      ></template
    >
  </el-dialog>
</template>
<style scoped>
.resource-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  margin-block: 12px;
}
.resource-toolbar .el-button + .el-button {
  margin-left: 0;
}
.resource-toolbar span,
p {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.resource-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
  gap: 16px;
}
.resource-source {
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius-card);
  background: var(--surface-sunken);
  overflow-wrap: anywhere;
}
p {
  margin-block: 8px;
}
</style>
