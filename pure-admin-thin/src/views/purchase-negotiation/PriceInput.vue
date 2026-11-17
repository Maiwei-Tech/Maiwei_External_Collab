<script setup lang="ts">
import { computed, ref } from "vue";
import { businessNumber } from "../../utils/business-number.mjs";
const props = withDefaults(
  defineProps<{ modelValue?: number; min?: number; max?: number }>(),
  { min: 0, max: Infinity }
);
const emit = defineEmits<{
  "update:modelValue": [value: number | undefined];
}>();
const editing = ref(false);
const draft = ref("");
const text = computed(() =>
  editing.value
    ? draft.value
    : props.modelValue == null
      ? ""
      : businessNumber(props.modelValue).replaceAll(",", "")
);
function focus() {
  draft.value = props.modelValue == null ? "" : String(props.modelValue);
  editing.value = true;
}
function input(value: string) {
  draft.value = value;
  const number = value.trim() === "" ? NaN : Number(value);
  emit("update:modelValue", Number.isFinite(number) ? number : undefined);
}
function blur() {
  if (props.modelValue != null) {
    const value = Math.min(props.max, Math.max(props.min, props.modelValue));
    if (value !== props.modelValue) emit("update:modelValue", value);
  }
  editing.value = false;
}
</script>
<template>
  <el-input
    :model-value="text"
    inputmode="decimal"
    @focus="focus"
    @input="input"
    @blur="blur"
  />
</template>
