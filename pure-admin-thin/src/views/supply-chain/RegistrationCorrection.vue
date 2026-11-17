<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type {
  RegistrationCorrectionData,
  Requirements,
  TaskDetail
} from "@/api/supply-chain";
import CandidateForm from "./CandidateForm.vue";
import {
  candidateInput,
  displayValue,
  editableRequirements,
  requirementMode,
  requirementName
} from "./logic";

const props = defineProps<{
  task: TaskDetail;
  disabled: boolean;
  saving: boolean;
}>();
const emit = defineEmits<{
  dirty: [value: boolean];
  submit: [taskId: number, data: RegistrationCorrectionData];
  cancel: [];
}>();
// The drawer keys this editor by task/version so a successful write resets the draft.
const snapshot = props.task.registration!.correction!;
const productName = ref(snapshot.product_name);
const requirements = ref<Requirements>({
  所属品类: "",
  ...editableRequirements(
    JSON.parse(JSON.stringify(snapshot.requirements)),
    requirementMode(
      props.task.workflow_version,
      props.task.registration.entry_mode
    )
  )
});
const candidate = ref(
  props.task.registration.entry_mode !== "direct" && snapshot.candidate
    ? candidateInput(snapshot.candidate)
    : null
);
const candidateBaseline = JSON.stringify(candidate.value);
const candidateForm = ref<InstanceType<typeof CandidateForm>>();
const error = ref("");
const baseline = JSON.stringify([
  productName.value,
  requirements.value,
  candidate.value
]);
const dirty = computed(
  () =>
    JSON.stringify([productName.value, requirements.value, candidate.value]) !==
    baseline
);
watch(dirty, value => emit("dirty", value), { immediate: true });
const categoryOptions = computed(() => {
  const options = props.task.registration.category_options || [];
  const current = requirements.value["所属品类"];
  return typeof current === "string" && current && !options.includes(current)
    ? [current, ...options]
    : options;
});
function submit() {
  if (props.disabled || props.saving || !props.task.registration.can_correct)
    return;
  error.value = "";
  if (!productName.value.trim()) {
    error.value = "请填写产品名称";
    return;
  }
  if (
    candidate.value &&
    JSON.stringify(candidate.value) !== candidateBaseline &&
    !candidateForm.value?.validateComplete()
  )
    return;
  emit("submit", props.task.id, {
    version: props.task.version,
    product_name: productName.value.trim(),
    requirements: JSON.parse(JSON.stringify(requirements.value)),
    ...(candidate.value ? { candidate: candidateInput(candidate.value) } : {})
  });
}
</script>

<template>
  <section class="sc-section" aria-label="修改领星录入资料">
    <h3>修改领星录入资料</h3>
    <p class="sc-muted">
      保存后将重新检查资料并上传领星。原审核保持通过，无需主管再次审批。
    </p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-form label-position="top" :disabled="disabled || saving">
      <el-form-item label="产品名称" required>
        <el-input v-model="productName" maxlength="300" />
      </el-form-item>
      <div class="sc-form-grid">
        <el-form-item
          v-for="(_, key) in requirements"
          :key="key"
          :label="requirementName(String(key))"
          class="sc-wide"
        >
          <el-select
            v-if="key === '所属品类'"
            v-model="requirements[key]"
            filterable
          >
            <el-option
              v-for="option in categoryOptions"
              :key="option"
              :label="option"
              :value="option"
            />
          </el-select>
          <span
            v-else-if="
              (typeof requirements[key] === 'object' &&
                requirements[key] !== null) ||
              (task.registration.supplier_identity_locked &&
                ['供应商名称', '供应商链接1'].includes(String(key)))
            "
          >
            {{ displayValue(requirements[key]) }}
          </span>
          <el-input
            v-else
            :model-value="
              requirements[key] == null ? '' : String(requirements[key])
            "
            type="textarea"
            :rows="2"
            :maxlength="
              ['寻源要求', '采购注意事项'].includes(String(key)) ? 20000 : 5000
            "
            @update:model-value="requirements[key] = $event"
          />
        </el-form-item>
      </div>
    </el-form>
    <p v-if="task.registration.supplier_identity_locked" class="sc-muted">
      供应商已经录入领星，供应商名称和采购链接保持原值。
    </p>
    <CandidateForm
      v-if="candidate"
      ref="candidateForm"
      v-model="candidate"
      :assets="task.assets"
      :disabled="disabled"
      :saving="saving"
      :uploading="false"
      :split-cost="task.workflow_version === 2"
      :procurement-component="Boolean(task.procurement_parent_id)"
      :supplier-identity-locked="task.registration.supplier_identity_locked"
      registration-correction
    />
    <div class="sc-actions">
      <el-button
        type="primary"
        :disabled="disabled"
        :loading="saving"
        @click="submit"
      >
        保存并重新上传领星
      </el-button>
      <el-button :disabled="disabled || saving" @click="emit('cancel')">
        取消修改
      </el-button>
    </div>
  </section>
</template>
