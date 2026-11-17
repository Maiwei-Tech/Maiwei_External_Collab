<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type { OpsQueueItem } from "@/api/ops-terminal";
import { useUserStoreHook } from "@/store/modules/user";
import { productIdentity } from "../model";
import { buildRestockRemark, latestRestockRemark, type RestockChoice } from "../restock-remark";

const props = defineProps<{
  row: OpsQueueItem | null;
  canSave: boolean;
  save: (row: OpsQueueItem, note: string) => Promise<unknown>;
}>();
const emit = defineEmits<{ close: []; saved: []; conflict: []; "busy-change": [value: boolean] }>();
const user = useUserStoreHook();
const choice = ref<RestockChoice>("");
const reason = ref("");
const error = ref("");
const saving = ref(false);
let active = true;
onActivated(() => { active = true; });
onBeforeUnmount(() => { active = false; });
onDeactivated(() => { active = false; });
watch(() => props.row ? productIdentity(props.row) : "", () => {
  const previous = props.row ? latestRestockRemark(props.row) : null;
  choice.value = previous?.choice || "";
  reason.value = previous?.reason || "";
  error.value = "";
}, { immediate: true });
watch(() => user.username, () => { emit("close"); });
const visible = computed({get: () => Boolean(props.row), set: value => { if (!value && !saving.value) emit("close"); }});
async function submit() {
  const row = props.row;
  if (!active || !row || saving.value || !props.canSave) return;
  let note: string;
  try { note = buildRestockRemark(choice.value, reason.value); }
  catch (cause) { error.value = cause instanceof Error ? cause.message : "请核对填写内容"; return; }
  const owner = user.username;
  const identity = productIdentity(row);
  saving.value = true;
  error.value = "";
  emit("busy-change", true);
  try {
    await props.save(row, note);
    if (!active || user.username !== owner || !props.row || productIdentity(props.row) !== identity) return;
    ElMessage.success("备货备注已保存");
    emit("saved");
    emit("close");
  } catch (cause: any) {
    if (!active || user.username !== owner) return;
    if (cause === "cancel" || cause === "close") return;
    error.value = cause?.response?.data?.detail || cause?.message || "保存失败，请核对反馈记录后重试";
    if (cause?.response?.status === 409) emit("conflict");
  } finally {
    saving.value = false;
    emit("busy-change", false);
  }
}
</script>

<template>
  <el-dialog v-model="visible" append-to-body title="填写备货备注" width="min(560px, 92vw)"
    :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
    <div v-if="row" class="restock-remark-form">
      <p>{{ row.localSku }} · {{ row.shop }} · {{ row.operator }}</p>
      <el-form label-position="top" @submit.prevent="submit">
        <el-form-item label="是否继续备货" required>
          <el-select v-model="choice" :disabled="saving" placeholder="请选择" aria-label="是否继续备货">
            <el-option label="是，继续备货" value="yes" />
            <el-option label="否，不备货／不采购" value="no" />
          </el-select>
        </el-form-item>
        <el-form-item label="原因" required>
          <el-input v-model="reason" type="textarea" :rows="4" :maxlength="160" show-word-limit
            :disabled="saving" placeholder="例如：利润太低不再采购、暂时库存足够，或继续备货的依据" aria-label="备货备注原因" />
        </el-form-item>
      </el-form>
      <p v-if="error" class="remark-error" role="alert">{{ error }}</p>
    </div>
    <template #footer>
      <el-button class="studio-ghost" :disabled="saving" @click="visible = false">取消</el-button>
      <el-button class="studio-primary" :loading="saving" :disabled="!canSave" @click="submit">保存备注</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.restock-remark-form { color: var(--ink-strong); font-size: var(--text-md); }
.restock-remark-form p { margin: 0 0 16px; overflow-wrap: anywhere; }
.restock-remark-form .el-select { width: 100%; }
.remark-error { color: var(--danger-ink); }
</style>
