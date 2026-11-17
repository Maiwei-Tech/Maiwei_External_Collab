<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import {
  fetchMyTagNames,
  fetchMyOfferTags,
  saveMyOfferTags
} from "@/api/ops-terminal";

const props = defineProps<{ sid: string; asin: string; sellerSku: string }>();
const tags = ref<string[]>([]);
const draft = ref<string[]>([]);
const options = ref<string[]>([]);
const editing = ref(false);
const busy = ref(false);
const ready = ref(false);
const error = ref("");
async function load() {
  busy.value = true;
  error.value = "";
  try {
    const [current, catalog] = await Promise.all([
      fetchMyOfferTags(props.asin, props.sid, props.sellerSku),
      fetchMyTagNames()
    ]);
    tags.value = current.tags;
    options.value = catalog.tags;
    ready.value = true;
  } catch {
    error.value = "标签读取失败";
  } finally {
    busy.value = false;
  }
}
function edit() {
  draft.value = [...tags.value];
  editing.value = true;
}
async function save() {
  busy.value = true;
  try {
    const result = await saveMyOfferTags(
      props.asin,
      props.sid,
      props.sellerSku,
      draft.value
    );
    tags.value = result.tags;
    options.value = [...new Set([...options.value, ...result.tags])];
    editing.value = false;
    ElMessage.success("我的标签已保存");
  } catch {
    ElMessage.error("标签保存失败，请重试（每个标签最多 32 字）");
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>

<template>
  <div class="personal-tags">
    <div class="tag-heading">
      <span>我的标签</span>
      <el-button v-if="ready && !editing" link type="primary" @click="edit"
        >编辑</el-button
      >
    </div>
    <template v-if="editing">
      <el-select
        v-model="draft"
        multiple
        filterable
        allow-create
        default-first-option
        :multiple-limit="10"
        :disabled="busy"
        placeholder="选择或输入标签后回车"
        aria-label="我的商品标签"
      >
        <el-option
          v-for="name in options"
          :key="name"
          :label="name"
          :value="name"
        />
      </el-select>
      <div class="tag-actions">
        <el-button size="small" :disabled="busy" @click="editing = false"
          >取消</el-button
        >
        <el-button size="small" type="primary" :loading="busy" @click="save"
          >保存</el-button
        >
      </div>
    </template>
    <div v-else class="tag-list">
      <el-tag v-for="name in tags" :key="name" effect="light">{{
        name
      }}</el-tag>
      <span v-if="ready && !tags.length" class="tag-empty">暂无标签</span>
      <el-button v-if="error" link type="danger" :loading="busy" @click="load"
        >{{ error }} · 重试</el-button
      >
      <span v-if="!ready && busy">加载中…</span>
    </div>
  </div>
</template>

<style scoped>
.personal-tags {
  width: 240px;
  max-width: 100%;
  text-align: left;
  border-top: 1px solid var(--el-border-color-lighter);
  padding-top: 8px;
  color: var(--ink-strong);
  font-size: var(--text-base);
}
.tag-heading,
.tag-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.tag-actions {
  margin-top: 8px;
  justify-content: flex-end;
}
.tag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.tag-empty {
  color: var(--ink-muted);
}
.personal-tags :deep(.el-tag) {
  font-size: var(--text-base);
  max-width: 100%;
  height: auto;
  white-space: normal;
  overflow-wrap: anywhere;
}
</style>
