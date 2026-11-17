<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage } from "element-plus";
import {
  getApprovalTemplate,
  publishApprovalTemplate,
  saveApprovalDraft
} from "@/api/approval";
import type { ApprovalDraft } from "../types";
import BaseInfoStep from "./components/BaseInfoStep.vue";
import FlowDesignStep from "./components/FlowDesignStep.vue";
import FormDesignStep from "./components/FormDesignStep.vue";
import MoreSettingsStep from "./components/MoreSettingsStep.vue";

defineOptions({ name: "ApprovalDesigner" });

const route = useRoute();
const router = useRouter();
const active = ref(0);
const loading = ref(false);
const saving = ref(false);
const draft = ref<ApprovalDraft>({
  baseConfig: {},
  formSchema: { fields: [] },
  flowSchema: { nodes: [] },
  settings: {}
});
const title = computed(() => draft.value.baseConfig?.name || "流程设计");

async function load() {
  loading.value = true;
  try {
    const res = await getApprovalTemplate(Number(route.params.id));
    draft.value = res.draft;
  } catch (error: any) {
    ElMessage.error(error?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

async function save() {
  saving.value = true;
  try {
    await saveApprovalDraft(Number(route.params.id), draft.value);
    ElMessage.success("已保存");
  } catch (error: any) {
    ElMessage.error(error?.message || "保存失败");
  } finally {
    saving.value = false;
  }
}

async function publish() {
  await save();
  try {
    await publishApprovalTemplate(Number(route.params.id));
    ElMessage.success("已发布");
    router.push("/approval/admin");
  } catch (error: any) {
    ElMessage.error(error?.message || "发布失败");
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading" class="designer">
    <div class="designer-head">
      <div>
        <h2>{{ title }}</h2>
        <p>基础信息、表单设计、流程设计、更多设置</p>
      </div>
      <div class="actions">
        <el-button :loading="saving" @click="save">保存草稿</el-button>
        <el-button type="primary" @click="publish">发布</el-button>
      </div>
    </div>
    <el-steps :active="active" finish-status="success" simple>
      <el-step title="基础信息" @click="active = 0" />
      <el-step title="表单设计" @click="active = 1" />
      <el-step title="流程设计" @click="active = 2" />
      <el-step title="更多设置" @click="active = 3" />
    </el-steps>
    <div class="designer-body">
      <BaseInfoStep v-if="active === 0" v-model="draft.baseConfig" />
      <FormDesignStep v-else-if="active === 1" v-model="draft.formSchema" />
      <FlowDesignStep
        v-else-if="active === 2"
        v-model="draft.flowSchema"
        :form-fields="draft.formSchema.fields"
      />
      <MoreSettingsStep v-else v-model="draft.settings" />
    </div>
  </div>
</template>

<style scoped>
.designer {
  padding: 16px;
}
.designer-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin-bottom: 14px;
}
h2 {
  margin: 0;
  font-size: 18px;
  color: var(--ink-strong);
}
p {
  margin: 6px 0 0;
  color: var(--ink-muted);
  font-size: 13px;
}
.actions {
  display: flex;
  gap: 8px;
}
.designer-body {
  margin-top: 16px;
  padding: 16px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
}
</style>
