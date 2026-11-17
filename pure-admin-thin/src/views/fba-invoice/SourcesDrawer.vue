<script setup lang="ts">
import { ref } from "vue";
import { ElMessage } from "element-plus";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  getInvoiceSources,
  saveInvoiceSources,
  discoverInvoiceSources,
  type SourceSettings,
  type SheetBinding
} from "@/api/fba-invoice";

const open = ref(false);
const loading = ref(false);
const error = ref("");
const settings = ref<SourceSettings | null>(null);
const folder = ref("");
const selected = ref("");
function message(e: any) {
  return e?.response?.data?.detail || "资料配置操作失败";
}
async function show() {
  open.value = true;
  loading.value = true;
  error.value = "";
  try {
    settings.value = await getInvoiceSources();
    selected.value = Object.keys(settings.value.data.departments)[0] || "";
  } catch (e) {
    error.value = message(e);
  } finally {
    loading.value = false;
  }
}
async function discover() {
  if (!settings.value) return;
  loading.value = true;
  try {
    const result = await discoverInvoiceSources(folder.value);
    for (const [name, entry] of Object.entries(result.data.departments)) {
      entry.source = settings.value.data.departments[name]?.source ?? "nas";
      settings.value.data.departments[name] = entry;
    }
    settings.value.data.vat = result.data.vat;
    settings.value.data.warehouse = result.data.warehouse;
    selected.value = Object.keys(settings.value.data.departments)[0] || "";
    ElMessage.success("已读取绑定草稿，请核对后保存；新部门默认继续使用 NAS");
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    loading.value = false;
  }
}
function normalize(binding: SheetBinding) {
  const url = new URL(binding.url);
  binding.spreadsheet_token =
    url.pathname.split("/").filter(Boolean).at(-1) || "";
  binding.sheet_id = url.searchParams.get("sheet") || binding.sheet_id;
}
async function save() {
  if (!settings.value) return;
  loading.value = true;
  try {
    for (const dept of Object.values(settings.value.data.departments))
      for (const binding of Object.values(dept.countries)) normalize(binding);
    for (const key of ["vat", "warehouse"] as const)
      if (settings.value.data[key]) normalize(settings.value.data[key]!);
    settings.value = await saveInvoiceSources(
      settings.value.data,
      settings.value.version
    );
    ElMessage.success("资料来源配置已保存");
  } catch (e) {
    ElMessage.error(
      e instanceof TypeError ? "请填写有效的在线表链接" : message(e)
    );
  } finally {
    loading.value = false;
  }
}
defineExpose({ show });
</script>

<template>
  <el-drawer
    v-model="open"
    class="studio-drawer"
    append-to-body
    title="发票资料来源"
    size="min(760px, calc(100vw - 24px))"
    :close-on-click-modal="!loading"
  >
    <div v-loading="loading" class="sources-form" :inert="loading">
      <NoticeBar
        v-if="error"
        tone="danger"
        title="无法读取配置"
        :description="error"
      />
      <template v-if="settings">
        <NoticeBar
          :tone="settings.enabled ? 'warning' : 'info'"
          :title="
            settings.enabled ? '在线资料服务已开启' : '在线资料服务尚未切流'
          "
          :description="
            settings.enabled
              ? '重复 SKU 取本部门、本国家最上方的第一条资料。保存后，后续发票立即按选定来源读取。'
              : '当前尚未切流，保存仅准备资料绑定。重复 SKU 取本部门、本国家最上方的第一条资料，差异在切流时核对补齐。'
          "
        />
        <label>资料文件夹链接</label>
        <el-input
          v-model="folder"
          aria-label="资料文件夹链接"
          placeholder="粘贴飞书云空间文件夹链接"
        />
        <el-button
          class="studio-ghost"
          :disabled="!folder.trim()"
          @click="discover"
          >读取文件夹绑定草稿</el-button
        >
        <label>发货部门</label>
        <el-select
          v-model="selected"
          aria-label="发货部门"
          placeholder="先读取文件夹绑定草稿"
          ><el-option
            v-for="(_, name) in settings.data.departments"
            :key="name"
            :label="name"
            :value="name"
        /></el-select>
        <template v-if="settings.data.departments[selected]">
          <label>本部门资料来源</label>
          <el-select
            v-model="settings.data.departments[selected].source"
            aria-label="本部门资料来源"
            ><el-option value="nas" label="NAS Excel" /><el-option
              value="feishu"
              label="飞书在线表格"
          /></el-select>
          <div
            v-for="(binding, country) in settings.data.departments[selected]
              .countries"
            :key="country"
            class="source-row"
          >
            <strong>{{ country }}</strong>
            <el-input
              v-model="binding.url"
              :aria-label="`${country}在线表链接`"
              placeholder="在线表链接"
            />
            <el-input
              v-model="binding.sheet_id"
              :aria-label="`${country}工作表ID`"
              placeholder="工作表 ID"
            />
          </div>
        </template>
        <template
          v-for="(label, key) in { vat: 'VAT 主表', warehouse: '仓库地址主表' }"
          :key="key"
        >
          <div v-if="settings.data[key]" class="source-row">
            <strong>{{ label }}</strong>
            <el-input
              v-model="settings.data[key]!.url"
              :aria-label="`${label}在线表链接`"
            />
            <el-input
              v-model="settings.data[key]!.sheet_id"
              :aria-label="`${label}工作表ID`"
            />
          </div>
        </template>
        <p>
          原始 Excel
          与在线表的差异在服务切流时核对。这里的扫描只准备绑定，不改表内资料。
        </p>
      </template>
    </div>
    <template #footer
      ><el-button class="studio-ghost" :disabled="loading" @click="open = false"
        >关闭</el-button
      ><el-button
        class="studio-primary"
        :disabled="!settings || !!error"
        :loading="loading"
        @click="save"
        >保存配置</el-button
      ></template
    >
  </el-drawer>
</template>

<style scoped>
.sources-form {
  display: grid;
  gap: 12px;
  font-size: var(--text-reading);
}
.source-row {
  display: grid;
  grid-template-columns: 1fr;
  gap: 8px;
  padding-block: 12px;
  border-top: 1px solid var(--line);
}
p {
  margin: 0;
  color: var(--ink-muted);
}
</style>
