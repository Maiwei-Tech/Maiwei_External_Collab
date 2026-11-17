<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  createApprovalInstance,
  getLaunchableApproval,
  listLaunchableApprovals
} from "@/api/approval";
import DynamicApprovalForm from "./components/DynamicApprovalForm.vue";
import type { ApprovalFormSchema, ApprovalTemplateSummary } from "./types";

defineOptions({ name: "ApprovalLaunch" });

const router = useRouter();
const loading = ref(false);
const submitting = ref(false);
const templates = ref<ApprovalTemplateSummary[]>([]);
const selected = ref<ApprovalTemplateSummary | null>(null);
const versionId = ref<number | null>(null);
const schema = ref<ApprovalFormSchema>({ fields: [] });
const formData = ref<Record<string, any>>({});

async function load() {
  loading.value = true;
  try {
    const res = await listLaunchableApprovals();
    templates.value = res.items || [];
  } catch (error: any) {
    ElMessage.error(error?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

async function choose(tpl: ApprovalTemplateSummary) {
  selected.value = tpl;
  formData.value = {};
  const detail = await getLaunchableApproval(tpl.id);
  versionId.value = detail.version.id;
  schema.value = (detail.version.snapshot.form_schema || {
    fields: []
  }) as ApprovalFormSchema;
}

function isEmpty(value: any) {
  return (
    value === undefined ||
    value === null ||
    value === "" ||
    (Array.isArray(value) && value.length === 0)
  );
}

async function submit() {
  if (!selected.value) return;
  const missing = (schema.value.fields || []).filter(
    field => field.required && isEmpty(formData.value[field.key])
  );
  if (missing.length) {
    ElMessage.warning(
      `请填写必填项:${missing.map(field => field.label).join("、")}`
    );
    return;
  }
  submitting.value = true;
  try {
    const res = await createApprovalInstance({
      templateId: selected.value.id,
      versionId: versionId.value,
      formData: formData.value
    });
    ElMessage.success("已发起");
    router.push(`/approval/detail/${res.id}`);
  } catch (error: any) {
    ElMessage.error(error?.message || "提交失败");
  } finally {
    submitting.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading" class="launch-page">
    <aside class="template-list">
      <div class="panel-title">可发起审批</div>
      <button
        v-for="tpl in templates"
        :key="tpl.id"
        class="template-item"
        :class="{ active: selected?.id === tpl.id }"
        @click="choose(tpl)"
      >
        <strong>{{ tpl.name }}</strong>
        <span>{{ tpl.description || "审批流程" }}</span>
      </button>
    </aside>
    <main class="launch-main">
      <div class="launch-head">
        <div>
          <div class="panel-title">{{ selected?.name || "选择一个审批" }}</div>
          <p>{{ selected?.description || "从左侧选择模板后填写表单。" }}</p>
        </div>
        <el-button
          type="primary"
          :disabled="!selected"
          :loading="submitting"
          @click="submit"
          >提交</el-button
        >
      </div>
      <DynamicApprovalForm
        v-if="selected"
        v-model="formData"
        :schema="schema"
      />
      <el-empty v-else description="请选择审批模板" />
    </main>
  </div>
</template>

<style scoped>
.launch-page {
  display: grid;
  grid-template-columns: 280px 1fr;
  gap: 16px;
  padding: 16px;
}
.template-list,
.launch-main {
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
}
.template-list {
  padding: 12px;
}
.panel-title {
  font-size: 16px;
  font-weight: 650;
  color: var(--ink-strong);
}
.template-item {
  width: 100%;
  display: grid;
  gap: 4px;
  margin-top: 10px;
  padding: 10px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: transparent;
  color: var(--ink-body);
  cursor: pointer;
}
.template-item.active {
  border-color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 8%, transparent);
}
.template-item span,
.launch-head p {
  font-size: 13px;
  color: var(--ink-muted);
}
.launch-main {
  padding: 16px;
}
.launch-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--line);
  padding-bottom: 12px;
}
@media (max-width: 860px) {
  .launch-page {
    grid-template-columns: 1fr;
  }
}
</style>
