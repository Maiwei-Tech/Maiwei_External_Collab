<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from "vue";
import { ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  quoteImportApi as api,
  type QuoteDraft,
  type QuoteDraftRow,
  type QuoteCheck
} from "@/api/logistics-quote-import";

const props = defineProps<{ aiConfigured: boolean }>();
const drafts = ref<any[]>([]),
  draft = ref<QuoteDraft>(),
  quotes = ref<Record<string, any>[]>([]);
const files = ref<File[]>([]),
  carrier = ref(""),
  uploadNotice = ref(""),
  busy = ref(false),
  progress = ref("");
const message = ref(""),
  failed = ref(false),
  selected = ref<string[]>([]),
  activeRow = ref("");
const checked = ref<QuoteCheck>(),
  sourceQuery = ref(""),
  sourceLimit = ref(150),
  filter = ref("all");
const history = ref<Record<string, any>[]>([]),
  showHistory = ref(false),
  stop = ref(false);
const saved = ref("");
const selectedSheets = ref<string[]>([]);
const sheetQuery = ref("");
const errorSummary = ref<HTMLElement>();
const fileInput = ref<HTMLInputElement>();
const bulk = ref({ currency: "", effective_from: "", unit: "", transport: "" });
const visibleSheets = computed(() =>
  (draft.value?.document.sheets || []).filter(
    sheet =>
      !sheetQuery.value ||
      sheet.name.toLowerCase().includes(sheetQuery.value.toLowerCase())
  )
);
const current = computed(() =>
  draft.value?.rows.find(row => row.id === activeRow.value)
);
const readOnly = computed(() => draft.value?.status === "published");
const dirty = computed(
  () =>
    draft.value &&
    saved.value !==
      JSON.stringify([
        draft.value.carrier,
        draft.value.rows,
        draft.value.document.layout_hint,
        draft.value.document.notice_text
      ])
);
const carriers = computed(() => [
  ...new Set(
    [
      ...quotes.value.map(row => row.carrier),
      ...drafts.value.map(row => row.carrier)
    ].filter(Boolean)
  )
]);
const ignoredSource = computed(
  () => new Set(draft.value?.document.auto_header_refs || [])
);
const sourceRows = computed(() =>
  Object.entries(draft.value?.document.cells || {}).filter(([ref, text]) =>
    sourceQuery.value
      ? `${ref} ${text}`.toLowerCase().includes(sourceQuery.value.toLowerCase())
      : !ignoredSource.value.has(ref)
  )
);
const checkMap = computed(
  () => new Map(checked.value?.items.map(item => [item.id, item]) || [])
);
const visibleRows = computed(() =>
  (draft.value?.rows || []).filter(
    row =>
      filter.value === "all" ||
      (filter.value === "issues"
        ? checkMap.value.get(row.id)?.issues.length
        : checkMap.value.get(row.id)?.change !== "未变化")
  )
);
const targets = computed(() =>
  quotes.value.filter(
    q =>
      q.carrier === draft.value?.carrier && q.country === current.value?.country
  )
);
const fields = [
  ["country", "目的国家"],
  ["channel", "渠道名称"],
  ["origin", "始发仓"],
  ["destination", "目的邮编分区 / 仓库 / 收货地区"],
  ["cargo", "货型（普货 / 带电等）"],
  ["tax", "税务方式（包税 / 递延等）"],
  ["effective_from", "生效日期（YYYY-MM-DD）"],
  ["aging_text", "承诺时效（注明自然日 / 工作日）"],
  ["volumetric_divisor", "计泡除数（未提供请在条款中说明）"]
] as const;

function accept(value: QuoteDraft) {
  if (draft.value?.id !== value.id)
    bulk.value = { currency: "", effective_from: "", unit: "", transport: "" };
  if (draft.value?.id !== value.id)
    selectedSheets.value =
      value.document.needs_preparation &&
      !value.document.prepared_sheets?.length
        ? []
        : value.document.sheets.map(sheet => sheet.name);
  draft.value = value;
  saved.value = JSON.stringify([
    value.carrier,
    value.rows,
    value.document.layout_hint,
    value.document.notice_text
  ]);
  if (!value.rows.some(row => row.id === activeRow.value))
    activeRow.value = value.rows[0]?.id || "";
  selected.value = selected.value.filter(id =>
    value.rows.some(row => row.id === id)
  );
}
function errorText(error: any) {
  return (
    error?.response?.data?.detail ||
    error?.message ||
    "操作未完成，请刷新查看草稿后重试"
  );
}
async function action(work: () => Promise<void>) {
  busy.value = true;
  message.value = "";
  failed.value = false;
  stop.value = false;
  try {
    await work();
  } catch (error) {
    message.value = errorText(error);
    failed.value = true;
    const status = (error as any)?.response?.status;
    if (status === 401 || status === 403) {
      draft.value = undefined;
      drafts.value = [];
      quotes.value = [];
      selected.value = [];
      checked.value = undefined;
      history.value = [];
      showHistory.value = false;
    }
  } finally {
    busy.value = false;
    progress.value = "";
  }
}
async function refresh() {
  const [list, prices] = await Promise.all([api.list(), api.quotes()]);
  drafts.value = list.batches;
  quotes.value = prices.quotes;
}
async function selectDraft(id: number) {
  if (dirty.value) {
    try {
      await ElMessageBox.confirm(
        "当前修改尚未保存，切换后会放弃这些修改。",
        "切换报价草稿",
        { confirmButtonText: "放弃修改并切换", cancelButtonText: "继续编辑" }
      );
    } catch {
      return;
    }
  }
  await action(async () => {
    accept(await api.get(id));
    checked.value = undefined;
    selected.value = [];
    sourceQuery.value = "";
  });
}
function edited(row?: QuoteDraftRow) {
  checked.value = undefined;
  if (row) row.confirmed = false;
}
function noticeEdited() {
  draft.value?.rows.forEach(row => (row.confirmed = false));
  edited();
}
function fillSelected() {
  if (!draft.value || readOnly.value || busy.value) return;
  let count = 0;
  for (const row of draft.value.rows) {
    if (!selected.value.includes(row.id)) continue;
    let changed = false;
    for (const key of [
      "currency",
      "effective_from",
      "unit",
      "transport"
    ] as const) {
      if (!row[key] && bulk.value[key]) {
        row[key] = bulk.value[key];
        changed = true;
      }
    }
    if (changed) {
      edited(row);
      count++;
    }
  }
  message.value = `已补填 ${count} 条的空白字段，原有值及单价保留；请逐条核对后确认。`;
}
async function save() {
  if (draft.value) accept(await api.save(draft.value));
}
async function recognize() {
  if (!draft.value || readOnly.value) return;
  if (dirty.value) await save();
  for (let index = 0; index < draft.value.chunks_total; index++) {
    if (stop.value) break;
    const sheet = draft.value.document.chunk_sheets?.[index];
    if (sheet && !selectedSheets.value.includes(sheet)) continue;
    if (draft.value.chunks_done.includes(index)) continue;
    progress.value = `AI 正在识别 ${draft.value.filename} · 第 ${index + 1} / ${draft.value.chunks_total} 片段`;
    accept(await api.recognize(draft.value, index));
  }
  checked.value = undefined;
  message.value = stop.value
    ? "已暂停，已完成的识别结果保存在草稿中。"
    : "识别结果已保存。请核对适用范围、单价和收费条款，再预检发布。";
}
async function prepare() {
  if (!draft.value || !selectedSheets.value.length) return;
  await action(async () => {
    if (dirty.value && !readOnly.value) await save();
    progress.value = "正在读取所选工作表；原件与已核对结果会保留…";
    accept(await api.prepare(draft.value!, selectedSheets.value));
    checked.value = undefined;
    message.value =
      "所选工作表已读取。请点击继续 AI 识别，也可以直接手工补填。";
  });
}
async function upload() {
  await action(async () => {
    if (dirty.value) throw new Error("请先保存当前草稿，再上传其他原表。");
    if (uploadNotice.value.trim() && files.value.length !== 1)
      throw new Error(
        "附带通知时请一次上传一份原表，避免把一家物流商的通知套用到其他文件。"
      );
    for (const file of files.value) {
      if (stop.value) break;
      progress.value = `正在保存原表：${file.name}`;
      const result = await api.upload(file, carrier.value, uploadNotice.value);
      accept(result);
      selected.value = [];
      checked.value = undefined;
      if (result.duplicate)
        message.value = "这份原表已经上传，已打开原有草稿；不会重复发布。";
      if (props.aiConfigured && result.status !== "published") {
        if (
          (result.document.needs_preparation && !result.chunks_total) ||
          result.chunks_total > 8
        )
          message.value =
            "原表已保存。大表请先选择需要识别的工作表，再读取并识别；收费条款请一并核对。";
        else await recognize();
      }
    }
    files.value = [];
    uploadNotice.value = "";
    if (fileInput.value) fileInput.value.value = "";
    await refresh();
  });
}
function newRow() {
  if (!draft.value) return;
  const row = {
    id: crypto.randomUUID(),
    tiers: [{ tier: "", price: "", price_ref: "" }],
    source_refs: [],
    questions: [],
    confirmed: false,
    suspended: false,
    replace_manual: false,
    ...Object.fromEntries(
      [
        ...fields.map(([key]) => key),
        "transport",
        "currency",
        "unit",
        "fees_note",
        "terms",
        "adjustment",
        "delta",
        "manual_reason"
      ].map(key => [key, ""])
    )
  } as QuoteDraftRow;
  draft.value.rows.push(row);
  activeRow.value = row.id;
  edited();
}
async function preview() {
  await action(async () => {
    await save();
    checked.value = await api.preview(draft.value!, selected.value);
    const first = checked.value.items.find(item => item.issues.length);
    if (first) {
      activeRow.value = first.id;
      failed.value = true;
      message.value = "预检发现待补信息，请按下方问题修改；现行报价未变。";
    } else
      message.value =
        "预检通过。请核对新旧价格和生效日期，再点击发布选中报价。";
  });
  if (checked.value && !checked.value.ready) {
    await nextTick();
    errorSummary.value?.focus();
    errorSummary.value?.scrollIntoView({ block: "center" });
  }
}
async function publish() {
  if (!draft.value || !checked.value?.ready || dirty.value) return;
  try {
    await ElMessageBox.confirm(
      `将发布选中的 ${selected.value.length} 条报价。按各自生效日期切换；未选渠道继续沿用。`,
      "发布报价",
      { confirmButtonText: "发布选中报价", cancelButtonText: "返回核对" }
    );
  } catch {
    return;
  }
  await action(async () => {
    let result: any;
    try {
      result = await api.publish(
        draft.value!,
        selected.value,
        checked.value!.token
      );
    } catch (error) {
      checked.value = undefined;
      const status = (error as any)?.response?.status;
      if (!status || status >= 500)
        throw new Error(
          "发布结果待核实。请先重新读取本批并查看改价历史，核对后再操作；不要重复提交。"
        );
      throw error;
    }
    accept(await api.get(draft.value!.id));
    checked.value = undefined;
    selected.value = [];
    await refresh();
    message.value = result.already_published
      ? "本批此前已发布，已刷新当前状态。"
      : `发布完成，已留存 ${result.version_ids.length} 个报价版本。未来日期的价格将在到期后展示。`;
  });
}
async function download() {
  await action(async () => {
    const data = await api.original(draft.value!.id),
      url = URL.createObjectURL(data);
    const link = document.createElement("a");
    link.href = url;
    link.download = draft.value!.filename;
    link.click();
    URL.revokeObjectURL(url);
  });
}
async function openHistory() {
  await action(async () => {
    history.value = (await api.history()).versions;
    showHistory.value = true;
  });
}
async function restore(id: number) {
  if (dirty.value) {
    message.value = "请先保存当前草稿，再建立恢复草稿。";
    failed.value = true;
    return;
  }
  await action(async () => {
    accept(await api.restore(id));
    showHistory.value = false;
    selected.value = [];
    checked.value = undefined;
    await refresh();
  });
}
function toggleRow(id: string) {
  selected.value = selected.value.includes(id)
    ? selected.value.filter(value => value !== id)
    : [...selected.value, id];
  checked.value = undefined;
}
function toggleAll() {
  const ids = visibleRows.value.map(row => row.id);
  const all = ids.every(id => selected.value.includes(id));
  selected.value = all
    ? selected.value.filter(id => !ids.includes(id))
    : [...new Set([...selected.value, ...ids])];
  checked.value = undefined;
}
function removeRow() {
  if (!draft.value || !current.value) return;
  const id = current.value.id;
  draft.value.rows = draft.value.rows.filter(row => row.id !== id);
  selected.value = selected.value.filter(value => value !== id);
  activeRow.value = draft.value.rows[0]?.id || "";
  edited();
}
function selectFile(event: Event) {
  files.value = Array.from((event.target as HTMLInputElement).files || []);
}
onMounted(() => action(refresh));
</script>

<template>
  <div class="quote-workbench">
    <PageHeader
      title="报价上传与发布"
      subtitle="上传物流商原表，AI 识别后核对；发布前不改现行价格。"
    >
      <el-button class="studio-ghost" :disabled="busy" @click="action(refresh)"
        >刷新</el-button
      >
      <el-button class="studio-ghost" :disabled="busy" @click="openHistory"
        >改价历史</el-button
      >
    </PageHeader>
    <NoticeBar
      v-if="message"
      :tone="failed ? 'danger' : 'info'"
      :title="message"
      role="status"
    />
    <NoticeBar
      v-if="!aiConfigured"
      tone="warning"
      title="AI 服务尚未配置"
      description="仍可上传原表、手工补填并预检；配置系统现有 AI 服务后即可自动识别。"
    />
    <SectionCard
      title="1. 上传物流商原表"
      subtitle="支持一次选择多份 Excel；同一批文件可指定同一物流商，留空时按文件名尝试识别。"
    >
      <div class="upload-fields">
        <label
          >物流商（选填）<el-select
            v-model="carrier"
            filterable
            allow-create
            default-first-option
            clearable
            :disabled="busy"
            placeholder="自动识别，无法确定时补填"
            ><el-option
              v-for="name in carriers"
              :key="name"
              :label="name"
              :value="name" /></el-select
        ></label>
        <label
          >Excel 原表（单份最多 15MB）<input
            type="file"
            ref="fileInput"
            multiple
            accept=".xlsx,.xls,.xlsm"
            :disabled="busy"
            @change="selectFile"
        /></label>
        <el-button
          class="studio-primary"
          :disabled="busy || !files.length"
          @click="upload"
          >{{ aiConfigured ? "上传并智能识别" : "上传原表"
          }}<span v-if="files.length"> · {{ files.length }} 份</span></el-button
        >
      </div>
      <label class="batch-notice"
        >本份物流商通知 / 航班安排（选填）<el-input
          v-model="uploadNotice"
          type="textarea"
          :rows="2"
          maxlength="5000"
          :disabled="busy"
          placeholder="粘贴涨价通知或航班安排；带通知时一次上传一份原表"
      /></label>
      <div v-if="busy" class="progress" role="status">
        {{ progress || "正在处理，请稍候…"
        }}<el-button
          v-if="progress.includes('识别')"
          class="studio-ghost"
          @click="stop = true"
          >本片完成后暂停</el-button
        >
      </div>
    </SectionCard>
    <SectionCard title="2. 核对识别结果" variant="strong">
      <template #extra
        ><el-select
          :model-value="draft?.id"
          :disabled="busy"
          filterable
          placeholder="继续处理已上传原表"
          @change="selectDraft"
          ><el-option
            v-for="item in drafts"
            :key="item.id"
            :value="item.id"
            :label="`#${item.id} · ${item.carrier || '物流商待确认'} · ${item.filename} · ${item.status === 'published' ? '已发布' : '待核对'}`" /></el-select
      ></template>
      <EmptyState
        v-if="!draft"
        title="上传一份物流商报价表开始"
        description="也可以从上方列表继续处理已保存的草稿。"
      />
      <template v-else>
        <div class="draft-top">
          <label
            >本份物流商<el-input
              v-model="draft.carrier"
              :disabled="busy || readOnly"
              @input="
                draft.rows.forEach(row => {
                  row.confirmed = false;
                  row.target_id = undefined;
                });
                edited();
              "
          /></label>
          <div>
            <strong>{{ draft.filename }}</strong>
            <p>
              识别 {{ draft.chunks_done.length }} /
              {{ draft.chunks_total }} 片段 ·
              {{ draft.rows.length }} 条待核对渠道
            </p>
          </div>
          <el-button class="studio-ghost" :disabled="busy" @click="download"
            >下载原件</el-button
          >
          <el-button
            class="studio-ghost"
            :disabled="busy"
            @click="selectDraft(draft.id)"
            >重新读取本批</el-button
          >
          <el-button
            v-if="!readOnly && draft.chunks_done.length < draft.chunks_total"
            class="studio-ghost"
            :disabled="busy || !aiConfigured || !selectedSheets.length"
            @click="action(recognize)"
            >继续 AI 识别</el-button
          >
        </div>
        <NoticeBar v-if="draft.error" tone="warning" :title="draft.error" />
        <label class="batch-notice"
          >本份补充通知（随发布留存，修改后需要重新核对）<el-input
            v-model="draft.document.notice_text"
            type="textarea"
            :rows="2"
            maxlength="5000"
            :disabled="busy || readOnly"
            placeholder="涨价通知、适用日期、航班安排；不代替原表单价或运输时效"
            @input="noticeEdited"
        /></label>
        <div v-if="draft.document.chunk_sheets" class="sheet-choice">
          <p>
            选择需要识别的工作表（报价、公共收费条款请一并核对；完整邮编表保留在原件中）
          </p>
          <label
            >查找工作表<el-input
              v-model="sheetQuery"
              clearable
              placeholder="输入国家或渠道名"
              :disabled="busy"
          /></label>
          <div class="review-toolbar">
            <span>已选 {{ selectedSheets.length }} 个工作表</span
            ><el-button
              class="studio-ghost"
              :disabled="busy"
              @click="selectedSheets = []"
              >清空选择</el-button
            >
          </div>
          <el-checkbox-group v-model="selectedSheets" :disabled="busy"
            ><el-checkbox
              v-for="sheet in visibleSheets"
              :key="sheet.name"
              :value="sheet.name"
              >{{ sheet.name }}{{ sheet.hidden ? "（隐藏表）" : ""
              }}{{ sheet.rows ? ` · ${sheet.rows}行` : "" }}</el-checkbox
            ></el-checkbox-group
          ><el-button
            v-if="draft.document.needs_preparation"
            class="studio-ghost"
            :disabled="busy || !selectedSheets.length"
            @click="prepare"
            >读取所选工作表</el-button
          >
        </div>
        <details v-if="draft.document.warnings.length" class="warnings">
          <summary>
            原表核对提醒 · {{ draft.document.warnings.length }} 项
          </summary>
          <p v-for="(warning, index) in draft.document.warnings" :key="index">
            {{ warning }}
          </p>
        </details>
        <details
          v-if="draft.document.unassigned_terms?.length"
          class="warnings"
          open
        >
          <summary>原表其他收费与注意事项 · 适用渠道待核对</summary>
          <p>
            以下片段没有运费基价，仍完整保留。请核对适用渠道，将相关内容补入对应报价的费用或限制条款，不会自动加价。
          </p>
          <template
            v-for="item in draft.document.unassigned_terms"
            :key="item.chunk_index"
          >
            <p>{{ item.fees_note }}</p>
            <p>{{ item.terms }}</p>
            <p>来源：{{ item.source_refs.join("、") }}</p>
          </template>
        </details>
        <fieldset class="review-layout" :disabled="busy">
          <section class="source-pane" aria-label="原表内容">
            <div class="pane-title">
              <h3>原表依据</h3>
              <span
                >{{ Object.keys(draft.document.cells).length }} 个单元格</span
              >
            </div>
            <label
              >查单元格 / 原文<el-input
                v-model="sourceQuery"
                clearable
                placeholder="例如 英国空运 或 Sheet1!D12"
                @input="sourceLimit = 150"
            /></label>
            <p class="muted">
              {{
                draft.document.sheets
                  .map(
                    sheet => `${sheet.name}${sheet.hidden ? "（隐藏表）" : ""}`
                  )
                  .join("、")
              }}
            </p>
            <div class="source-cells" tabindex="0">
              <div
                v-for="[ref, value] in sourceRows.slice(0, sourceLimit)"
                :key="ref"
                class="source-cell"
              >
                <code>{{ ref }}</code
                ><span>{{ value }}</span>
              </div>
              <p v-if="!sourceRows.length">
                没有匹配内容。图片或未缓存公式请下载原件核对。
              </p>
              <el-button
                v-if="sourceRows.length > sourceLimit"
                class="studio-ghost"
                @click="sourceLimit += 150"
                >继续查看 · 剩余
                {{ sourceRows.length - sourceLimit }} 个单元格</el-button
              >
            </div>
          </section>
          <section
            class="review-pane"
            aria-label="标准化报价核对"
            :inert="busy || readOnly"
          >
            <div class="pane-title">
              <h3>渠道与价格</h3>
              <el-button class="studio-ghost" @click="newRow"
                >手工补一条</el-button
              >
            </div>
            <div class="review-toolbar">
              <el-select v-model="filter" aria-label="核对结果筛选"
                ><el-option label="全部渠道" value="all" /><el-option
                  label="仅待补信息（先预检）"
                  value="issues" /><el-option
                  label="仅变化渠道（先预检）"
                  value="changed" /></el-select
              ><span>已选 {{ selected.length }} 条 · 点击渠道编辑</span>
            </div>
            <details v-if="!readOnly" class="bulk-fill">
              <summary>
                批量补填已选渠道的空白信息 · {{ selected.length }} 条
              </summary>
              <div class="edit-fields">
                <label
                  >已核实币种<el-select
                    v-model="bulk.currency"
                    clearable
                    placeholder="请选择"
                  >
                    <el-option
                      v-for="value in [
                        'CNY',
                        'USD',
                        'EUR',
                        'GBP',
                        'AUD',
                        'CAD',
                        'JPY',
                        'HKD'
                      ]"
                      :key="value"
                      :value="value"
                      :label="value"
                    /> </el-select
                ></label>
                <label
                  >已核实生效日期<el-date-picker
                    v-model="bulk.effective_from"
                    type="date"
                    value-format="YYYY-MM-DD"
                    placeholder="请选择"
                /></label>
                <label
                  >已核实计费单位<el-select
                    v-model="bulk.unit"
                    clearable
                    placeholder="请选择"
                  >
                    <el-option
                      v-for="value in ['kg', 'm³', '票', '件']"
                      :key="value"
                      :value="value"
                      :label="value"
                    /> </el-select
                ></label>
                <label
                  >已核实运输方式<el-select
                    v-model="bulk.transport"
                    clearable
                    placeholder="请选择"
                  >
                    <el-option label="空运 / 空派" value="air" /><el-option
                      label="海运 / 海派"
                      value="sea"
                    /><el-option label="卡航 / 陆运" value="land" /><el-option
                      label="铁路"
                      value="rail"
                    /> </el-select
                ></label>
              </div>
              <p>仅补空白，不覆盖原值；不改价、不代替逐条确认。</p>
              <el-button
                class="studio-ghost"
                :disabled="busy || !selected.length"
                @click="fillSelected"
                >补填所选空白</el-button
              >
            </details>
            <el-table
              :data="visibleRows"
              row-key="id"
              class="studio-table"
              max-height="340"
              @row-click="row => (activeRow = row.id)"
            >
              <el-table-column width="52">
                <template #header
                  ><el-checkbox
                    aria-label="选择或取消当前筛选的全部报价"
                    :model-value="
                      visibleRows.length > 0 &&
                      visibleRows.every(row => selected.includes(row.id))
                    "
                    :indeterminate="
                      visibleRows.some(row => selected.includes(row.id)) &&
                      !visibleRows.every(row => selected.includes(row.id))
                    "
                    @change="toggleAll"
                /></template>
                <template #default="{ row }"
                  ><el-checkbox
                    :aria-label="`选择报价：${row.country} ${row.channel}`"
                    :model-value="selected.includes(row.id)"
                    @change="toggleRow(row.id)"
                /></template>
              </el-table-column>
              <el-table-column label="国家 / 渠道" min-width="180"
                ><template #default="{ row }"
                  ><button
                    class="row-link"
                    :aria-pressed="activeRow === row.id"
                    @click.stop="activeRow = row.id"
                  >
                    <strong>{{ row.country || "国家待填" }}</strong
                    ><span>{{ row.channel || "渠道待填" }}</span>
                  </button></template
                ></el-table-column
              >
              <el-table-column label="新报价" min-width="140"
                ><template #default="{ row }"
                  ><span v-if="row.delta"
                    >调价 {{ row.delta }} {{ row.currency }}/{{
                      row.unit
                    }}</span
                  ><span v-else
                    >{{
                      row.tiers
                        .map(
                          t => `${t.price || "待填"}（${t.tier || "档位待填"}）`
                        )
                        .join("；")
                    }}
                    {{ row.currency }}/{{ row.unit }}</span
                  ></template
                ></el-table-column
              >
              <el-table-column label="核对" width="120"
                ><template #default="{ row }"
                  ><StatusBadge
                    :tone="
                      checkMap.get(row.id)?.issues.length
                        ? 'warning'
                        : row.confirmed
                          ? 'success'
                          : 'neutral'
                    "
                    >{{
                      checkMap.get(row.id)?.issues.length
                        ? `${checkMap.get(row.id).issues.length} 项待补`
                        : row.confirmed
                          ? "已核对"
                          : "待核对"
                    }}</StatusBadge
                  ></template
                ></el-table-column
              >
            </el-table>
            <div v-if="current" :key="current.id" class="row-editor">
              <el-button class="studio-ghost" @click="removeRow"
                >移除此草稿行（现行渠道不变）</el-button
              >
              <h3>编辑渠道 · {{ current.channel || "新增渠道" }}</h3>
              <p
                v-for="(question, index) in current.questions"
                :key="index"
                class="question"
              >
                AI 提醒：{{ question }}
              </p>
              <div
                v-if="checkMap.get(current.id)?.issues.length"
                class="error-summary"
                role="alert"
                ref="errorSummary"
                tabindex="-1"
              >
                <p
                  v-for="(issue, index) in checkMap.get(current.id).issues"
                  :key="index"
                >
                  {{ issue.message }}
                </p>
              </div>
              <label
                >对应系统已有渠道（选填，避免同渠道因名称不同而重复新增）<el-select
                  v-model="current.target_id"
                  clearable
                  filterable
                  placeholder="未指定时按完整条件匹配；无匹配则新增"
                  @change="edited(current)"
                  ><el-option
                    v-for="target in targets"
                    :key="target.id"
                    :value="target.id"
                    :label="target.channel" /></el-select
              ></label>
              <div class="edit-fields">
                <label v-for="[key, label] in fields" :key="key"
                  >{{ label
                  }}<el-input v-model="current[key]" @input="edited(current)"
                /></label>
                <label
                  >运输方式<el-select
                    v-model="current.transport"
                    @change="edited(current)"
                    ><el-option label="空运" value="air" /><el-option
                      label="海运"
                      value="sea" /><el-option
                      label="卡航 / 陆运"
                      value="land" /><el-option
                      label="铁路"
                      value="rail" /></el-select
                ></label>
                <label
                  >币种<el-select
                    v-model="current.currency"
                    @change="edited(current)"
                    ><el-option
                      v-for="unit in [
                        'CNY',
                        'USD',
                        'EUR',
                        'GBP',
                        'AUD',
                        'CAD',
                        'JPY',
                        'HKD'
                      ]"
                      :key="unit"
                      :label="unit === 'CNY' ? 'CNY 人民币' : unit"
                      :value="unit" /></el-select
                ></label>
                <label
                  >计费单位<el-select
                    v-model="current.unit"
                    @change="edited(current)"
                    ><el-option
                      v-for="unit in ['kg', 'm³', '票', '件']"
                      :key="unit"
                      :label="unit"
                      :value="unit" /></el-select
                ></label>
              </div>
              <div class="pane-title">
                <h3>全部价档</h3>
                <el-button
                  class="studio-ghost"
                  @click="
                    current.tiers.push({ tier: '', price: '', price_ref: '' });
                    edited(current);
                  "
                  >加一个价档</el-button
                >
              </div>
              <div
                v-for="(tier, index) in current.tiers"
                :key="index"
                class="tier-fields"
              >
                <label
                  >重量 / 适用档位<el-input
                    v-model="tier.tier"
                    placeholder="如 ≥21kg 且 ＜100kg"
                    @input="edited(current)"
                /></label>
                <label
                  >单价<el-input
                    v-model="tier.price"
                    inputmode="decimal"
                    @input="edited(current)"
                /></label>
                <label
                  >原表单元格<el-input
                    v-model="tier.price_ref"
                    placeholder="工作表!D12"
                    @input="edited(current)"
                /></label>
                <el-button
                  class="studio-ghost"
                  @click="sourceQuery = tier.price_ref"
                  >定位</el-button
                ><el-button
                  class="studio-ghost"
                  @click="
                    current.tiers.splice(index, 1);
                    edited(current);
                  "
                  >移除</el-button
                >
              </div>
              <details class="adjustment">
                <summary>只有涨跌通知，没有完整新价</summary>
                <p>
                  填有正负号的增量；预检会核对旧价币种、单位并计算新价。没有可靠基价时请补绝对单价。
                </p>
                <label
                  >每个价档统一增减（选填）<el-input
                    v-model="current.delta"
                    placeholder="例如 +3 或 -1.5；留空使用上方绝对单价"
                    @input="edited(current)" /></label
                ><label
                  >调价通知原文<el-input
                    v-model="current.adjustment"
                    type="textarea"
                    @input="edited(current)"
                /></label>
              </details>
              <label
                >全部费用（品名费 / 类目费 /
                清关费等，保留金额、单位及条件；未提供需注明）<el-input
                  v-model="current.fees_note"
                  type="textarea"
                  :rows="3"
                  @input="edited(current)"
              /></label>
              <label
                >完整适用条件与限制（最低收费 / 起运重 /
                偏远及超长条件等）<el-input
                  v-model="current.terms"
                  type="textarea"
                  :rows="3"
                  @input="edited(current)"
              /></label>
              <label
                >人工补填 / 修正依据<el-input
                  v-model="current.manual_reason"
                  type="textarea"
                  :rows="2"
                  placeholder="单价没有原表坐标时必填，说明来自哪里及修正原因"
                  @input="edited(current)"
              /></label>
              <el-checkbox v-model="current.suspended" @change="edited(current)"
                >该渠道停发</el-checkbox
              >
              <el-checkbox v-model="current.replace_manual" @change="edited()"
                >如已有人工报价，我确认本次新价替换人工价</el-checkbox
              >
              <el-checkbox v-model="current.confirmed" @change="edited()"
                >已核对原表、全部适用范围、价档及附加费用</el-checkbox
              >
              <details>
                <summary>
                  本物流商格式提示（核对发布后供同格式识别参考）
                </summary>
                <el-input
                  v-model="draft.document.layout_hint"
                  type="textarea"
                  @input="edited()"
                />
              </details>
            </div>
          </section>
        </fieldset>
        <div v-if="checked" class="comparison" aria-label="发布前价格变化">
          <h3>3. 发布前核对 · {{ checked.items.length }} 条</h3>
          <div v-for="item in checked.items" :key="item.id" class="compare-row">
            <strong
              >{{ item.after.country }} · {{ item.after.channel }} ·
              {{ item.change }}</strong
            ><span>原价：{{ item.before.quote_raw || "无现行报价" }}</span
            ><span>新价：{{ item.after.quote_raw || "待补全" }}</span
            ><span>生效：{{ item.after.quote_date }}</span
            ><span v-if="item.scheduled_after?.length" class="question"
              >另有
              {{ item.scheduled_after.join("、") }}
              生效的已发布版本，之后仍会按计划切换。</span
            >
          </div>
        </div>
        <div v-if="!readOnly" class="publish-bar">
          <span
            >{{ dirty ? "有未保存修改" : "草稿已保存" }} ·
            只更新选中渠道，其他渠道继续沿用</span
          ><el-button
            class="studio-ghost"
            :disabled="busy"
            @click="
              action(async () => {
                await save();
                message = '草稿已保存，现行报价未变。';
              })
            "
            >保存草稿</el-button
          ><el-button
            class="studio-ghost"
            :disabled="busy || !selected.length"
            @click="preview"
            >预检选中报价</el-button
          ><el-button
            class="studio-primary"
            :disabled="busy || dirty || !checked?.ready"
            @click="publish"
            >发布选中报价</el-button
          >
        </div>
        <NoticeBar
          v-else
          tone="info"
          title="本批报价已发布"
          description="需要修正时，从改价历史建立新草稿；历史记录会保留。"
        />
      </template>
    </SectionCard>
    <el-drawer
      v-model="showHistory"
      title="报价版本与恢复"
      class="studio-drawer"
      size="min(900px, 96vw)"
    >
      <p>恢复会建立新的核对草稿；确认发布后生效，历史版本继续保留。</p>
      <div v-for="version in history" :key="version.id" class="history-row">
        <strong
          >{{ version.snapshot.carrier }} · {{ version.snapshot.country }} ·
          {{ version.snapshot.channel }}</strong
        >
        <p>{{ version.snapshot.quote_raw || "无报价 / 停用留档" }}</p>
        <p>
          {{
            version.effective_from === "0001-01-01"
              ? "首次发布前留档"
              : `${version.effective_from} 起生效`
          }}
          · {{ version.reason }} · 操作人 #{{ version.created_by }}
        </p>
        <el-button
          class="studio-ghost"
          :disabled="busy"
          @click="restore(version.id)"
          >用此版本建立恢复草稿</el-button
        >
      </div>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.quote-workbench {
  display: grid;
  gap: 16px;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.sheet-choice {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
  font-size: var(--text-reading);
}
.sheet-choice :deep(.el-checkbox-group) {
  max-height: 220px;
  overflow: auto;
  margin: 12px 0;
}
.sheet-choice :deep(.el-checkbox) {
  height: auto;
  min-height: 36px;
  white-space: normal;
}
.sheet-choice :deep(.el-checkbox__label) {
  white-space: normal;
  overflow-wrap: anywhere;
  font-size: var(--text-reading);
}
label:not(.el-checkbox):not(.el-radio) {
  display: grid;
  gap: 6px;
  min-width: 0;
  font-size: var(--text-reading);
}
input[type="file"] {
  max-width: 100%;
  font: inherit;
}
.upload-fields,
.draft-top,
.review-toolbar,
.pane-title,
.publish-bar,
.progress {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.upload-fields {
  align-items: end;
}
.batch-notice,
.bulk-fill {
  margin-top: 16px;
}
.bulk-fill {
  padding-block: 12px;
  border-block: 1px solid var(--line);
}
.bulk-fill summary {
  cursor: pointer;
}
.bulk-fill p {
  color: var(--ink-muted);
}
.upload-fields > label:first-child {
  width: 240px;
}
.draft-top {
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.draft-top > label {
  width: 220px;
}
.draft-top p,
.muted,
.progress,
.review-toolbar,
.pane-title > span,
.history-row p {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.review-layout {
  border: 0;
  margin: 16px 0;
  padding: 0;
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(240px, 0.8fr) minmax(0, 1.4fr);
  gap: 20px;
}
.source-pane {
  min-width: 0;
  border-right: 1px solid var(--line);
  padding-right: 16px;
}
.source-cells {
  max-height: 780px;
  overflow: auto;
  margin-top: 12px;
}
.source-cell {
  padding: 10px 0;
  border-bottom: 1px solid var(--line);
  display: grid;
  gap: 6px;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.source-cell code {
  font: inherit;
  color: var(--ink-muted);
}
.review-pane {
  min-width: 0;
}
h3 {
  font-size: var(--text-md);
  color: var(--ink-strong);
  font-weight: 600;
  margin: 12px 0;
}
.pane-title {
  justify-content: space-between;
}
.review-toolbar {
  margin: 8px 0;
}
.review-toolbar :deep(.el-select) {
  width: 210px;
}
.row-link {
  display: grid;
  gap: 6px;
  background: transparent;
  border: 0;
  text-align: left;
  color: var(--ink-body);
  font: inherit;
  cursor: pointer;
  width: 100%;
  padding: 8px 0;
}
.row-link[aria-pressed="true"] {
  color: var(--brand-ink);
}
.row-link span {
  overflow-wrap: anywhere;
}
.row-editor {
  display: grid;
  gap: 12px;
  margin-top: 16px;
  border-top: 1px solid var(--line);
}
.edit-fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.tier-fields {
  display: grid;
  grid-template-columns:
    minmax(100px, 1fr) minmax(70px, 0.6fr) minmax(100px, 1fr)
    auto auto;
  gap: 8px;
  align-items: end;
}
.question,
.error-summary,
.warnings {
  font-size: var(--text-reading);
  color: var(--warning-ink);
}
.warnings p {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.error-summary {
  padding: 12px;
  background: var(--danger-bg);
  color: var(--danger-ink);
  border-radius: var(--radius-control);
}
.error-summary p {
  margin: 6px 0;
}
.warnings,
.adjustment {
  margin: 12px 0;
}
details summary {
  cursor: pointer;
  padding: 8px 0;
  font-size: var(--text-reading);
}
.publish-bar {
  position: sticky;
  bottom: 0;
  padding: 16px 0;
  background: var(--surface-panel);
  border-top: 1px solid var(--line);
  z-index: 2;
}
.publish-bar > span {
  flex: 1;
  font-size: var(--text-reading);
  min-width: 160px;
}
.compare-row,
.history-row {
  display: grid;
  gap: 8px;
  padding: 14px 0;
  border-bottom: 1px solid var(--line);
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.compare-row strong {
  font-weight: 600;
}
.row-editor :deep(.el-checkbox) {
  height: auto;
  white-space: normal;
  margin: 0;
}
.row-editor :deep(.el-checkbox__label) {
  white-space: normal;
  font-size: var(--text-reading);
}
:deep(.el-input__inner),
:deep(.el-textarea__inner),
:deep(.el-select__selected-item) {
  font-size: var(--text-base);
}
@media (max-width: 1000px) {
  .review-layout {
    grid-template-columns: minmax(0, 1fr);
  }
  .source-pane {
    border-right: 0;
    padding-right: 0;
  }
  .source-cells {
    max-height: 300px;
  }
  .tier-fields {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 600px) {
  .edit-fields {
    grid-template-columns: minmax(0, 1fr);
  }
  .upload-fields > label,
  .upload-fields > label:first-child,
  .draft-top > label {
    width: 100%;
  }
  .publish-bar {
    position: static;
  }
}
</style>
