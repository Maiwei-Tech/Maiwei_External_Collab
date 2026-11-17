<script setup lang="ts">
import { computed, ref } from "vue";
import OwnerTransfer from "./OwnerTransfer.vue";
import type { ProductContext } from "./product-context";
import {
  planPrefixes,
  readPlanChoice,
  planDeadline,
  ownerSuggestionSeparator
} from "./plan-choice";
const props = defineProps<{
  modelValue: string;
  disabled?: boolean;
  savedValue?: string;
  label?: string;
  productContext?: ProductContext;
}>();
const emit = defineEmits<{
  "update:modelValue": [value: string];
  transferred: [];
}>();
const exceptionMenu = ref(false),
  transferOpen = ref(false);
const choice = computed(() => readPlanChoice(props.modelValue));
const committed = computed(
  () =>
    props.savedValue !== undefined &&
    !!props.modelValue &&
    props.modelValue === props.savedValue
);
const resultText = computed(() => {
  const c = choice.value;
  if (c.kind === "disposal") return `弃置${c.value}`;
  if (c.kind === "ship") return `${c.value} 发走`;
  if (c.kind === "exception")
    return `异常：${c.value}${c.suggestedOwner ? `；建议负责人：${c.suggestedOwner}` : ""}`;
  return props.modelValue;
});
const options = [
  { key: "disposal", label: "弃置" },
  { key: "ship", label: "发走" },
  { key: "exception", label: "异常" }
];
function choose(kind: string) {
  if (kind === "exception") {
    exceptionMenu.value = true;
    return;
  }
  exceptionMenu.value = false;
  emit("update:modelValue", planPrefixes[kind] || "");
}
function otherException() {
  exceptionMenu.value = false;
  emit("update:modelValue", planPrefixes.exception);
}
function update(value: string) {
  emit(
    "update:modelValue",
    planPrefixes[choice.value.kind] +
      (value || "") +
      (choice.value.kind === "exception" && choice.value.suggestedOwner
        ? ownerSuggestionSeparator + choice.value.suggestedOwner
        : "")
  );
}
</script>
<template>
  <div class="plan-choice">
    <div
      class="plan-choice-actions"
      role="group"
      :aria-label="label || '处理方案'"
    >
      <el-button
        v-for="option in modelValue || exceptionMenu ? [] : options"
        :key="option.key"
        class="studio-ghost"
        :class="{ 'is-selected': choice.kind === option.key }"
        :aria-pressed="choice.kind === option.key"
        :disabled="disabled"
        @click="choose(option.key)"
        >{{ option.label }}</el-button
      >
      <strong v-if="modelValue">{{
        committed
          ? resultText
          : options.find(o => o.key === choice.kind)?.label || modelValue
      }}</strong>
      <el-button
        v-if="modelValue"
        class="studio-ghost"
        :disabled="disabled"
        @click="choose('')"
        >清空</el-button
      >
    </div>
    <div
      v-if="exceptionMenu"
      class="plan-choice-actions"
      role="group"
      aria-label="异常类型"
    >
      <el-button
        class="studio-primary"
        :disabled="disabled || !productContext"
        @click="transferOpen = true"
        >负责人分配错误</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="disabled"
        @click="otherException"
        >其他异常</el-button
      >
      <el-button class="studio-ghost" @click="exceptionMenu = false"
        >返回</el-button
      >
      <span v-if="!productContext" class="plan-choice-note"
        >负责人转交请逐条商品操作。</span
      >
    </div>
    <span v-if="!modelValue" class="plan-choice-note"
      >如果分配错误或商品信息错误，请点击“异常”进行处理。</span
    >
    <OwnerTransfer
      :context="transferOpen && productContext ? productContext : null"
      @close="transferOpen = false"
      @transferred="
        exceptionMenu = false;
        emit('update:modelValue', '');
        emit('transferred');
      "
    />
    <template v-if="!committed">
      <label v-if="choice.kind === 'disposal'" class="plan-field">
        <span>店铺名（必填）</span>
        <el-input
          :model-value="choice.value"
          :disabled="disabled"
          maxlength="200"
          aria-label="弃置店铺名"
          placeholder="填写需要弃置的店铺名"
          @update:model-value="update"
        />
      </label>
      <label v-else-if="choice.kind === 'ship'" class="plan-field">
        <span>发走月份（必填）</span>
        <el-date-picker
          :model-value="choice.value"
          type="month"
          value-format="YYYY-MM"
          format="YYYY年MM月"
          :disabled="disabled"
          aria-label="发走月份"
          placeholder="选择发走月份"
          @update:model-value="update"
        />
        <span class="plan-choice-note">{{
          planDeadline(modelValue)
            ? `预测延长至 ${planDeadline(modelValue)}，非实际结算费用`
            : "按所选月份最后一天预测延长费用"
        }}</span>
      </label>
      <div v-else-if="choice.kind === 'exception'" class="plan-field">
        <span>异常原因（必填）</span>
        <el-input
          :model-value="choice.value"
          type="textarea"
          :autosize="{ minRows: 2, maxRows: 5 }"
          maxlength="1800"
          :disabled="disabled"
          aria-label="异常原因"
          placeholder="说明需要采购核对或修正的信息"
          @update:model-value="update"
        />
        <span class="plan-choice-note"
          >保存后由采购在“每日库存与方案”的“只看异常”中共同处理。</span
        >
      </div>
      <div v-else-if="modelValue" class="plan-choice-note">
        历史方案：{{ modelValue }}。更改时请先清空再选择方案。
      </div>
      <span v-else-if="!exceptionMenu" class="plan-choice-note"
        >尚未填写，默认延长；预测费用需要确定发走月份。</span
      >
    </template>
  </div>
</template>
<style scoped>
.plan-choice,
.plan-field {
  display: grid;
  gap: 8px;
  min-width: 0;
}
.plan-choice-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.plan-choice-actions .el-button + .el-button {
  margin-left: 0;
}
.plan-choice-note,
.plan-field {
  font-size: var(--text-reading);
  line-height: 1.6;
}
.plan-choice-note {
  color: var(--ink-muted);
}
.plan-choice-actions .is-selected {
  color: var(--brand-ink);
  border-color: var(--brand-600);
  background: var(--surface-sunken);
}
.plan-field :deep(.el-date-editor) {
  width: 100%;
  max-width: 100%;
}
</style>
