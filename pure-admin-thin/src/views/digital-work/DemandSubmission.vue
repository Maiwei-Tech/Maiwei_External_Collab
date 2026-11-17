<script setup lang="ts">
import { ref } from "vue";
import { ElMessage, type UploadUserFile } from "element-plus";
import {
  saveDemand,
  submitDemandWithFiles,
  type Demand,
  type DemandInput,
  type Meta
} from "@/api/digital-work";
import DemandFields from "./DemandFields.vue";
import { errorText } from "./constants";

const props = defineProps<{ meta: Meta }>();
const emit = defineEmits<{ created: [value: Demand] }>();
const form = ref<DemandInput>({
  title: "",
  description: "",
  requester_id: props.meta.user_id,
  owner_id: null,
  priority: "normal",
  cycle: "once",
  cycle_note: "",
  frequency: 1,
  baseline_hours: 0,
  baseline_unknown: true,
  estimated_hours: 0,
  due_date: null,
  acceptance: "",
  sop_url: "",
  recording_url: ""
});
const saving = ref(false);
const attempted = ref(false);
const references = ref<string[]>([]);
const files = ref<UploadUserFile[]>([]);

async function submit() {
  if (saving.value) return;
  attempted.value = true;
  if (!form.value.title.trim() || !form.value.description.trim()) {
    ElMessage.warning("请填写需求名称和说明");
    return;
  }
  if (!form.value.baseline_unknown && !(form.value.baseline_hours > 0)) {
    references.value = ["reference"];
    ElMessage.warning("请填写原流程单次耗时，或勾选暂不量化");
    return;
  }
  saving.value = true;
  try {
    const selected = files.value.flatMap(file => (file.raw ? [file.raw] : []));
    const result = selected.length
      ? await submitDemandWithFiles(form.value, selected)
      : await saveDemand(form.value);
    ElMessage.success("需求已提交，等待负责人分配");
    emit("created", result);
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <el-form
    :model="form"
    label-position="top"
    novalidate
    :disabled="saving"
    @submit.prevent="submit"
  >
    <DemandFields
      v-model="form"
      v-model:references="references"
      :meta="meta"
      :attempted-save="attempted"
    />
    <section class="attachments" aria-label="需求附件">
      <h3>需求附件</h3>
      <el-upload
        v-model:file-list="files"
        :auto-upload="false"
        multiple
        :limit="10"
        :disabled="saving"
        accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv,.png,.jpg,.jpeg,.gif,.webp,.zip,.7z,.rar"
        :on-exceed="() => ElMessage.warning('每条需求最多 10 个附件')"
      >
        <el-button :disabled="saving">选择附件</el-button>
        <template #tip>
          <p class="help">
            支持文档、表格、图片和压缩包；最多 10 个，单个 10MB、合计
            30MB。点击提交需求时一并上传。
          </p>
        </template>
      </el-upload>
    </section>
    <div class="submission-footer">
      <el-button type="primary" native-type="submit" :loading="saving"
        >提交需求</el-button
      >
      <span>提交后进入 {{ meta.coordinator_name }} 的待分配</span>
    </div>
  </el-form>
</template>

<style scoped lang="scss">
.attachments {
  margin-top: 20px;
  h3 {
    margin: 0 0 10px;
    color: var(--ink-strong);
    font-size: var(--text-base);
    font-weight: 600;
  }
}
.help {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.submission-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px 18px;
  padding-top: 20px;
  margin-top: 20px;
  border-top: 1px solid var(--line);
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
</style>
