<script setup lang="ts">
import { ref } from "vue";
import { submitOperatorMarketKeywords } from "@/api/ops-terminal";

const props = defineProps<{ sid: string }>();
const input = ref("");
const saving = ref(false);
const error = ref("");
const result = ref("");

async function save() {
  if (saving.value) return;
  error.value = "";
  result.value = "";
  const words = input.value
    .split(/\r?\n/)
    .map(s => s.trim())
    .filter(Boolean);
  if (!words.length || words.length > 20 || words.some(s => s.length > 120)) {
    error.value = "请填写 1–20 个关键词，一行一个，每个不超过 120 字符。";
    return;
  }
  saving.value = true;
  try {
    const response = await submitOperatorMarketKeywords(props.sid, words);
    result.value = `${response.marketplace} 已收录：${response.keywords.map(k => k.keyword).join("、")}。同站点已有词保留原执行状态。`;
    input.value = "";
  } catch {
    error.value =
      "保存失败，请检查店铺权限或稍后重试。重复提交不会重置 RPA 状态。";
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <details class="operator-keywords">
    <summary>运营关键词 · 填写市场报告采集词</summary>
    <p>
      站点跟随当前店铺。保存到 RPA
      关键词表，由现有任务导出报告；不修改上方流量词。
    </p>
    <label :for="`operator-keywords-${sid}`"
      >关键词（一行一个，最多 20 个）</label
    >
    <el-input
      :id="`operator-keywords-${sid}`"
      v-model="input"
      type="textarea"
      :rows="3"
      :maxlength="2500"
      :disabled="saving"
      placeholder="例如：lunch bag"
    />
    <div class="keyword-submit">
      <el-button
        class="studio-primary"
        :loading="saving"
        :disabled="!sid"
        @click="save"
        >保存关键词</el-button
      >
      <span>按站点去重，不关联或覆盖当前产品的反查结果。</span>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="result" role="status">{{ result }}</p>
  </details>
</template>

<style scoped>
.operator-keywords {
  margin-top: 12px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
  font-size: 14px;
  color: var(--ink-body);
}
summary {
  cursor: pointer;
  color: var(--ink-strong);
}
p {
  margin: 10px 0;
  overflow-wrap: anywhere;
}
label {
  display: block;
  margin-bottom: 8px;
}
.keyword-submit {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  margin-top: 10px;
}
.keyword-submit span {
  color: var(--ink-muted);
}
.error {
  color: var(--danger-ink);
}
</style>
