<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import {
  fetchReminderSettings,
  fetchReminderRecords,
  previewReminders,
  saveReminderSettings,
  type ReminderSettings,
  type ReminderPreview,
  type ReminderRecord
} from "@/api/restock-reports";

const settings = ref<ReminderSettings | null>(null);
const enabled = ref(false);
const purchases = ref<number[]>([]);
const preview = ref<ReminderPreview | null>(null);
const confirmed = ref(false);
const busy = ref(false);
const error = ref("");
const saved = ref("");
const records = ref<ReminderRecord[]>([]);
const recordError = ref("");
const total = ref(0);
const page = ref(1);
let alive = true;
let recordGeneration = 0;
const body = () => ({
  enabled: enabled.value,
  purchaseUserIds: purchases.value,
  version: settings.value!.version,
  previewToken: preview.value?.previewToken,
  confirmed: confirmed.value
});
watch(
  [enabled, purchases],
  () => {
    preview.value = null;
    confirmed.value = false;
    saved.value = "";
  },
  { deep: true }
);
async function loadRecords() {
  const version = ++recordGeneration;
  recordError.value = "";
  records.value = [];
  try {
    const data = await fetchReminderRecords(page.value);
    if (alive && version === recordGeneration) {
      records.value = data.items;
      total.value = data.total;
    }
  } catch (e: any) {
    if (alive && version === recordGeneration)
      recordError.value = e.response?.data?.detail || "发送记录读取失败";
  }
}
async function load() {
  busy.value = true;
  error.value = "";
  preview.value = null;
  confirmed.value = false;
  try {
    const data = await fetchReminderSettings();
    if (!alive) return;
    settings.value = data;
    enabled.value = data.enabled;
    purchases.value = data.purchaseUserIds || [];
    await loadRecords();
  } catch (e: any) {
    if (alive) error.value = e.response?.data?.detail || "提醒设置读取失败";
  } finally {
    if (alive) busy.value = false;
  }
}
async function inspect() {
  busy.value = true;
  error.value = "";
  preview.value = null;
  confirmed.value = false;
  try {
    const data = await previewReminders(body());
    if (alive) preview.value = data;
  } catch (e: any) {
    if (alive)
      error.value = e.response?.data?.detail || "预览失败，尚未发送消息";
  } finally {
    if (alive) busy.value = false;
  }
}
async function save() {
  busy.value = true;
  error.value = "";
  saved.value = "";
  try {
    const data = await saveReminderSettings(body());
    if (!alive) return;
    settings.value = { ...settings.value!, ...data };
    preview.value = null;
    confirmed.value = false;
    saved.value = data.enabled
      ? "自动提醒已开启；调度将在工作时间按规则检查，保存本身不立即群发。"
      : "自动提醒已关闭，后续检查不会发送新消息。";
  } catch (e: any) {
    if (alive)
      error.value =
        e.response?.data?.detail ||
        "保存结果未确认，请重新加载核对开关状态后再操作";
  } finally {
    if (alive) busy.value = false;
  }
}
onMounted(load);
onBeforeUnmount(() => {
  alive = false;
  recordGeneration++;
});
</script>

<template>
  <div class="reminder-content">
    <NoticeBar
      tone="info"
      title="提醒谁、什么时候提醒"
      description="运营收到自己需要处理或跟进的任务；采购下单和到货事项发给指定采购负责人。仅提醒试点店铺，收件人须有相应菜单和店铺数据权限；任务已处理后不再催办。"
    />
    <NoticeBar v-if="error" tone="danger" :title="error" />
    <el-button :loading="busy" @click="load">重新加载设置与记录</el-button>
    <template v-if="settings">
      <SectionCard title="自动提醒设置">
        <p>
          当前保存状态：<StatusBadge
            :tone="settings.enabled ? 'success' : 'neutral'"
            >{{ settings.enabled ? "已开启" : "未开启" }}</StatusBadge
          >
        </p>
        <p>发送机器人：{{ settings.botName }}</p>
        <p>{{ settings.schedule }}</p>
        <p class="explanation">
          同一人每天最多收到一份汇总。明确发送失败最多尝试3次；断网或进程中断导致结果不确定时，保留记录，不自动重发。
        </p>
        <el-form v-if="settings.canManage" label-position="top">
          <el-form-item label="采购提醒收件人"
            ><el-select
              v-model="purchases"
              multiple
              filterable
              :disabled="busy"
              placeholder="选择负责采购跟进的人员"
              ><el-option
                v-for="u in settings.users"
                :key="u.id"
                :value="u.id"
                :label="u.name"
            /></el-select>
            <p class="explanation">
              有采购跟进事项时，须选择有对应店铺权限的采购负责人，才能开启提醒。此设置不授予新的数据权限。
            </p></el-form-item
          >
          <el-form-item label="是否启用自动提醒"
            ><el-switch
              v-model="enabled"
              :disabled="busy"
              active-text="开启"
              inactive-text="关闭"
          /></el-form-item>
          <div class="actions">
            <el-button :loading="busy" @click="inspect"
              >预览收件人和提醒内容</el-button
            ><el-button
              type="primary"
              :loading="busy"
              :disabled="
                enabled &&
                (!preview ||
                  !confirmed ||
                  !preview.fresh ||
                  !!preview.blocked.length ||
                  preview.missingPurchaseRecipient)
              "
              @click="save"
              >{{
                enabled ? "保存并开启自动提醒" : "保存并关闭自动提醒"
              }}</el-button
            >
          </div>
          <template v-if="preview">
            <NoticeBar
              v-if="!preview.fresh"
              title="今天的数据尚未更新成功，请更新后再开启"
            />
            <NoticeBar
              v-if="preview.missingPurchaseRecipient"
              title="部分采购事项尚无可接收提醒的负责人，请核对所选人员及其店铺权限"
            />
            <NoticeBar
              v-for="b in preview.blocked"
              :key="b.recipientId"
              :title="`${settings.users?.find(u => u.id === b.recipientId)?.name || '收件账号'}：${b.reason}`"
            />
            <p v-if="!preview.items.length">
              当前没有可发送的提醒内容。开启后，后续工作日出现符合条件的任务才会发送。
            </p>
            <details
              v-for="(item, i) in preview.items"
              :key="item.recipientId"
              :open="i === 0"
            >
              <summary>{{ item.recipient }} · 查看完整消息</summary>
              <p class="message-preview">{{ item.content }}</p>
              <a :href="item.url" target="_blank" rel="noopener noreferrer"
                >打开消息中的处理入口</a
              >
            </details>
            <el-checkbox v-model="confirmed" :disabled="busy"
              >已核对收件人、完整中文消息和处理入口，同意按上述规则自动提醒</el-checkbox
            >
          </template>
        </el-form>
        <NoticeBar v-if="saved" tone="info" :title="saved" />
      </SectionCard>
      <SectionCard
        title="提醒发送记录"
        subtitle="普通账号仅看本人；管理员可看全部。等待发送、明确失败和结果待核实分别记录。"
        flush
      >
        <NoticeBar v-if="recordError" tone="danger" :title="recordError" />
        <el-table v-else :data="records" class="studio-table"
          ><el-table-column type="expand"
            ><template #default="{ row }"
              ><p class="message-preview">
                {{ row.content || row.diagnostic || "尚未生成消息内容" }}
              </p></template
            ></el-table-column
          ><el-table-column
            prop="date"
            label="提醒日期"
            min-width="110"
          /><el-table-column
            prop="recipient"
            label="收件人"
            min-width="100"
          /><el-table-column
            prop="statusLabel"
            label="发送结果"
            min-width="225"
          /><el-table-column
            prop="attempts"
            label="已尝试"
            width="90"
          /><el-table-column label="说明" min-width="250"
            ><template #default="{ row }">{{
              row.diagnostic ||
              (row.sentAt
                ? `发送于 ${row.sentAt.replace("T", " ").slice(0, 16)}`
                : "等待下次检查")
            }}</template></el-table-column
          ><template #empty>尚无发送记录</template></el-table
        >
        <template #footer
          ><el-pagination
            v-model:current-page="page"
            :page-size="20"
            :total="total"
            layout="prev, pager, next, total"
            @current-change="loadRecords"
        /></template>
      </SectionCard>
    </template>
  </div>
</template>

<style scoped lang="scss">
.reminder-content {
  display: flex;
  flex-direction: column;
  gap: 16px;
  font-size: var(--text-reading);
  line-height: 1.7;
}
.reminder-content > .el-button {
  align-self: flex-start;
}
.explanation {
  color: var(--ink-muted);
  margin: 8px 0;
}
.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.actions .el-button {
  margin: 0;
}
.message-preview {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 12px 20px;
  font-size: var(--text-reading);
  color: var(--ink-body);
}
details {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
summary {
  cursor: pointer;
  font-weight: 600;
}
:deep(.el-select) {
  max-width: 520px;
  width: 100%;
}
:deep(.el-form-item__content) {
  display: block;
}
:deep(.el-form-item__label),
:deep(.el-table),
:deep(.el-checkbox__label) {
  font-size: var(--text-reading);
}
:deep(.el-checkbox) {
  height: auto;
  margin-top: 12px;
}
:deep(.el-checkbox__label) {
  white-space: normal;
}
</style>
