<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { readRestockDays, saveRestockDays, restockDaysIdentity, type OpsQueueItem, type RestockDaysResult } from "@/api/ops-terminal";
import { useUserStoreHook } from "@/store/modules/user";
import { queueExecutionColumns } from "../queue-execution-columns";

const props = defineProps<{ row: OpsQueueItem | null }>();
const emit = defineEmits<{ close: []; saved: [] }>();
const user = useUserStoreHook();
const loading = ref(false), saving = ref(false), error = ref("");
const days = ref<number>(), result = ref<RestockDaysResult>();
let generation = 0, active = true, controller: AbortController | undefined;
const currentDays = computed(() => props.row ? queueExecutionColumns(props.row).targetDays : null);
const visible = computed({ get: () => Boolean(props.row), set: value => { if (!value && !saving.value) emit("close"); } });
function stop() { active = false; generation++; controller?.abort(); emit("close"); }
onActivated(() => { active = true; });
onBeforeUnmount(stop); onDeactivated(stop);
watch(() => user.username, () => { generation++; controller?.abort(); emit("close"); });
async function load() {
  controller?.abort(); controller = new AbortController();
  const version = ++generation, owner = user.username, row = props.row;
  result.value = undefined; error.value = ""; saving.value = false;
  loading.value = Boolean(row);
  if (!row) return;
  try {
    const response = await readRestockDays(row, controller.signal);
    if (!active || generation !== version || owner !== user.username) return;
    result.value = response;
    days.value = response.setting.days ?? currentDays.value ?? undefined;
  } catch (cause: any) {
    if (generation === version && active && owner === user.username)
      error.value = cause?.response?.data?.detail || "读取失败，请重试";
  } finally { if (generation === version) loading.value = false; }
}
watch(() => props.row ? JSON.stringify(restockDaysIdentity(props.row)) : "", load, { immediate: true });
async function submit(automatic = false) {
  const row = props.row, revision = result.value?.setting.revision;
  if (!active || !row || loading.value || saving.value || revision == null) return;
  if (!automatic && (!Number.isSafeInteger(days.value) || days.value! < 1 || days.value! > 180)) {
    error.value = "请填写1～180的整数天数"; return;
  }
  const version = generation, owner = user.username;
  saving.value = true; error.value = "";
  try {
    const response = await saveRestockDays(row, automatic ? null : days.value!, revision);
    if (!active || generation !== version || owner !== user.username) return;
    row.restockDaysSetting = response.setting;
    ElMessage.success("备货天数已保存，下次生成使用；本次建议数量未改动");
    emit("saved"); emit("close");
  } catch (cause: any) {
    if (active && version === generation && owner === user.username)
      error.value = cause?.response?.data?.detail || "保存结果未确认，请重开查看记录后再决定是否重试";
  } finally { if (generation === version) saving.value = false; }
}
function time(value?: string) { return value?.replace("T", " ").slice(0, 16) || "—"; }
</script>

<template>
  <el-dialog v-model="visible" title="修改备货天数" append-to-body width="min(560px, 92vw)"
    :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
    <div v-if="row" class="days-form">
      <p>{{ row.localSku }} · {{ row.shop }}</p>
      <p>本次采用：{{ currentDays == null ? '未记录' : `${currentDays} 天` }}。修改仅用于下次生成，本次采购和发货建议数量保持不变。</p>
      <p>首补、D级保护及停补等业务规则仍由生成器核对。</p>
      <p v-if="loading" role="status">正在读取备货天数及修改记录…</p>
      <el-form v-else-if="result" label-position="top" @submit.prevent="submit()">
        <p>当前设置：{{ result.setting.days == null ? '自动规则' : `${result.setting.days} 天` }}</p>
        <el-form-item label="下次备货天数（1～180天）" required>
          <el-input-number v-model="days" :min="1" :max="180" :precision="0" :disabled="saving"
            aria-label="下次备货天数" controls-position="right" />
          <span>天</span>
        </el-form-item>
        <details v-if="result.history.length" class="days-history">
          <summary>修改记录（最近 {{ result.history.length }} 条）</summary>
          <div v-for="entry in result.history" :key="entry.revision" class="days-history-entry">
            <strong>{{ entry.previousDays == null ? '自动规则' : `${entry.previousDays} 天` }} → {{ entry.days == null ? '自动规则' : `${entry.days} 天` }}</strong>
            <span>{{ entry.createdBy }} · {{ time(entry.createdAt) }}</span>
          </div>
        </details>
      </el-form>
      <p v-if="error" class="days-error" role="alert">{{ error }}</p>
      <el-button v-if="!result && !loading" class="studio-ghost" @click="load">重新读取</el-button>
    </div>
    <template #footer>
      <div class="days-dialog-actions">
      <el-button class="studio-ghost" :disabled="saving" @click="visible = false">取消</el-button>
      <el-button class="studio-ghost" :disabled="loading || saving || !result || result.setting.days == null" @click="submit(true)">恢复自动规则</el-button>
      <el-button class="studio-primary" :loading="saving" :disabled="loading || !result" @click="submit()">保存，下次生成生效</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.days-form { color: var(--ink-body); font-size: var(--text-base); }
.days-form p { margin: 0 0 16px; overflow-wrap: anywhere; }
.days-form :deep(.el-form-item__content) { gap: 8px; }
.days-history summary { color: var(--ink-muted); cursor: pointer; }
.days-history-entry { display: flex; flex-direction: column; gap: 6px; padding-block: 10px; border-bottom: 1px solid var(--line); overflow-wrap: anywhere; }
.days-history-entry span { color: var(--ink-muted); }
.days-error { color: var(--danger-ink); }
.days-dialog-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.days-dialog-actions :deep(.el-button) { margin-left: 0; }
</style>
