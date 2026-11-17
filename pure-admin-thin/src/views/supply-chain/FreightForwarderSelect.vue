<script setup lang="ts">
import { computed } from "vue";
import { freightForwarderName, freightForwarders } from "./logic";

const props = defineProps<{ modelValue?: unknown }>();
const emit = defineEmits<{ "update:modelValue": [value: string] }>();
const selected = computed(() => freightForwarderName(props.modelValue));
const unknown = computed(
  () =>
    selected.value &&
    !freightForwarders.some(option => option.name === selected.value)
);
</script>

<template>
  <el-select
    :model-value="selected"
    aria-label="头程货代"
    clearable
    value-on-clear=""
    placeholder="未选择货代（体积重除数 6000）"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <el-option
      v-if="unknown"
      :value="selected"
      :label="`${selected}（未识别，请重新选择）`"
      disabled
    />
    <el-option
      v-for="option in freightForwarders"
      :key="option.name"
      :value="option.name"
      :label="`${option.name === '袋数' ? '袋数 / 袋你飞' : option.name}（除数 ${option.divisor}）`"
    />
  </el-select>
  <p class="sc-muted">
    {{
      unknown
        ? "当前货代未识别，无法计算利润；请选择货代或明确清空。"
        : "未选择货代时，体积重除数默认 6000。"
    }}
  </p>
</template>
