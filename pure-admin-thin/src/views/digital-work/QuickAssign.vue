<script setup lang="ts">
import AssignmentDevelopers from "./AssignmentDevelopers.vue";
import { developmentPlan, checkedMembers } from "./developmentAssignment";
import { ref } from "vue";
import { ElMessage } from "element-plus";
import { assignDemand, type Demand, type Meta } from "@/api/digital-work";
import { errorText, today } from "./constants";
const props = defineProps<{ demand: Demand; meta: Meta }>();
const emit = defineEmits<{ changed: [] }>();
const open = ref(false),
  saving = ref(false),
  error = ref("");
const form = ref({
  ...developmentPlan(),
  owner_id: null as number | null,
  due_date: "",
  estimated_hours: 0,
  note: ""
});
function begin() {
  form.value = {
    ...developmentPlan(props.demand),
    owner_id: props.demand.owner_id,
    due_date: props.demand.due_date || "",
    estimated_hours: props.demand.estimated_hours,
    note: ""
  };
  error.value = "";
  open.value = true;
}
async function save() {
  if (!form.value.owner_id) {
    error.value = "请选择开发人";
    return;
  }
  saving.value = true;
  error.value = "";
  try {
    const result = await assignDemand(props.demand.id, {
      ...form.value,
      developers: checkedMembers(form.value, form.value.owner_id),
      due_date: form.value.due_date || null,
      owner_id: form.value.owner_id,
      version: props.demand.version
    });
    open.value = false;
    if (result.notification && !result.notification.ok) {
      ElMessage.warning(result.notification.message);
    } else {
      ElMessage.success(
        result.notification?.message ||
          "已分配，开发人可在看板池的“我负责开发”中处理"
      );
    }
    emit("changed");
  } catch (e) {
    error.value = errorText(e);
  } finally {
    saving.value = false;
  }
}
</script>
<template>
  <el-button link @click="begin">{{
    demand.owner_id ? "调整分工" : "快速分配"
  }}</el-button>
  <el-dialog
    v-model="open"
    title="分配开发任务"
    width="min(640px, 95vw)"
    append-to-body
    :close-on-click-modal="false"
    :show-close="!saving"
    :close-on-press-escape="!saving"
  >
    <strong
      >{{ demand.owner_id ? "调整分工" : "分配" }} DW-{{ demand.id }}</strong
    >
    <el-form label-position="top" :disabled="saving">
      <AssignmentDevelopers
        v-model:owner-id="form.owner_id"
        v-model:development-mode="form.development_mode"
        v-model:developers="form.developers"
        :meta="meta"
      />
      <el-form-item label="计划完成日（选填）"
        ><el-date-picker
          v-model="form.due_date"
          type="date"
          value-format="YYYY-MM-DD"
          :disabled-date="d => d < new Date(today() + 'T00:00:00')"
      /></el-form-item>
      <el-form-item label="预计工时（小时）"
        ><el-input-number v-model="form.estimated_hours" :min="0" :max="100000"
      /></el-form-item>
      <el-form-item label="交接说明（选填）"
        ><el-input
          v-model="form.note"
          type="textarea"
          :rows="2"
          maxlength="2000"
          placeholder="开发目标、交付要求"
      /></el-form-item>
    </el-form>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-button :disabled="saving" @click="open = false">取消</el-button>
    <el-button type="primary" :loading="saving" @click="save">{{
      demand.owner_id ? "保存调整" : "确认分配"
    }}</el-button>
  </el-dialog>
</template>
