<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { ElMessageBox } from "element-plus";
import {
  precheckImport,
  refreshImportComponents,
  mergeIdenticalImportRows,
  keepDuplicateImportRow,
  type ImportPreview,
  type ImportRow,
  type ImportPrecheck,
  type ImportIssue
} from "@/api/supply-chain";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import AssetImage from "./AssetImage.vue";
import ImportRowEditor from "./ImportRowEditor.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import {
  displayValue,
  errorMessage,
  importRowAvailable,
  RequestGate,
  skuKey
} from "./logic";

const props = defineProps<{
  batch: ImportPreview;
  selection: number[];
  disabled: boolean;
}>();
const emit = defineEmits<{
  toggle: [row: ImportRow, checked: unknown];
  saved: [result: ImportPreview];
  open: [id: number];
  prechecked: [result: ImportPrecheck];
  invalidated: [];
  uncertain: [];
  refresh: [];
  busy: [value: boolean];
  dirty: [value: boolean];
}>();
const filter = ref("all");
const jingpu = computed(() => props.batch.receipt.direct_mode === "jingpu");
const requiredBySelection = (row: ImportRow) =>
  jingpu.value &&
  props.batch.rows.some(
    parent =>
      props.selection.includes(parent.row_number) &&
      parent.direct_role === "combo" &&
      String(parent.requirements["组合明细"] || "")
        .split(";")
        .some(part => skuKey(part.split("*")[0]) === skuKey(row.sku))
  );
const view = ref("edit");
const activeId = ref<number>();
const report = ref<ImportPrecheck | null>(null);
const checking = ref(false);
const saving = ref(false);
const dirty = ref(false);
const error = ref("");
const unknown = ref(false);
const editorEpoch = ref(0);
const editor = ref<InstanceType<typeof ImportRowEditor>>();
const errorSummary = ref<HTMLElement>();
const gate = new RequestGate();
const failedRegistration = (row: ImportRow) =>
  row.registration?.reference_review?.status !== "pending" &&
  ["failed", "blocked", "conflict", "verification_required"].includes(
    row.registration?.status || ""
  );
const busy = computed(
  () => props.disabled || checking.value || saving.value || unknown.value
);
const active = computed(
  () =>
    props.batch.rows.find(row => row.row_number === activeId.value) ||
    props.batch.rows[0]
);
const finding = (row: ImportRow) =>
  report.value?.rows.find(item => item.row_number === row.row_number);
function issues(row: ImportRow): ImportIssue[] {
  const checked = finding(row);
  if (checked && !row.result) return checked.issues;
  const fields = [
    "SKU",
    "产品名称",
    "供应商名称",
    "供应商链接1",
    "供应商起订量",
    "产品成本（¥）",
    "采购物流费",
    "长(cm)",
    "宽(cm)",
    "高(cm)",
    "实重(kg)",
    "所属品类",
    "country",
    "sale_price",
    "组合明细"
  ];
  const messages = [
    ...row.errors,
    ...(failedRegistration(row) ? [row.registration!.message] : []),
    ...(row.duplicate ? ["SKU已有内网任务，请查看原任务"] : [])
  ];
  return messages.map(message => ({
    message:
      message === "Duplicate SKU in workbook"
        ? "本工作簿存在重复SKU，请核对相同行后合并"
        : message,
    fields: fields.filter(
      field => message.includes(field) && (field !== "SKU" || !row.sku)
    )
  }));
}
const state = (row: ImportRow) =>
  failedRegistration(row)
    ? "blocked"
    : row.result
      ? "processed"
      : row.reference
        ? "referenced"
        : issues(row).length
          ? "blocked"
          : "ready";
const options = computed(() => [
  { value: "all", label: "全部", count: props.batch.rows.length },
  {
    value: "referenced",
    label: "引用已有子品",
    count: props.batch.rows.filter(row => !!row.reference).length
  },
  {
    value: "blocked",
    label: "待修正",
    count: props.batch.rows.filter(row => state(row) === "blocked").length
  },
  {
    value: "ready",
    label: jingpu.value ? "可录入" : report.value ? "预检通过" : "待预检",
    count: props.batch.rows.filter(row => state(row) === "ready").length
  },
  {
    value: "processed",
    label: "已处理",
    count: props.batch.rows.filter(row => state(row) === "processed").length
  }
]);
const visible = computed(() =>
  props.batch.rows.filter(
    row => filter.value === "all" || state(row) === filter.value
  )
);
const planned = computed(() => active.value && finding(active.value)?.preview);
const previewFields = [
  ["product_name", "产品名称"],
  ["developer", "开发人"],
  ["category", "所属品类"],
  ["supplier_name", "供应商"],
  ["supplier_url", "采购链接"],
  ["moq", "起订量"],
  ["product_price_cny", "商品单价（元）"],
  ["purchase_freight_cny", "每件采购运费（元）"],
  ["purchase_cost_cny", "领星采购成本（元）"],
  ["length_cm", "产品长（cm）"],
  ["width_cm", "产品宽（cm）"],
  ["height_cm", "产品高（cm）"],
  ["net_weight_g", "产品净重（g）"],
  ["purchase_remark", "采购备注"]
];
const label = (row: ImportRow) =>
  row.registration?.reference_review?.status === "pending"
    ? "待组长复核"
    : row.reference
      ? "已存在，可引用"
      : row.registration?.status === "completed" && row.registration?.verified
        ? "已录入领星"
        : row.registration?.status === "verification_required"
          ? "只核验，不重建"
          : row.registration?.status === "failed" ||
              row.registration?.status === "blocked" ||
              row.registration?.status === "conflict"
            ? "录入异常"
            : row.result
              ? row.result.status === "skipped"
                ? "已跳过"
                : "已确认 / 查看进度"
              : state(row) === "blocked"
                ? "待修正"
                : jingpu.value
                  ? "可录入"
                  : report.value
                    ? "预检通过"
                    : "待预检";
function invalidate() {
  report.value = null;
  emit("invalidated");
}
function changed(value: boolean) {
  dirty.value = value;
  emit("dirty", value);
  if (value) invalidate();
}
function select(row: ImportRow) {
  if (busy.value || dirty.value) return;
  activeId.value = row.row_number;
  view.value = row.can_edit && !row.result ? "edit" : "preview";
  error.value = "";
}
async function focusIssue(issue: ImportIssue) {
  view.value = "edit";
  await nextTick();
  if (issue.fields[0]) await editor.value?.focusField(issue.fields[0]);
}
function saved(result: ImportPreview) {
  dirty.value = false;
  emit("dirty", false);
  invalidate();
  emit("saved", result);
}
async function refreshComponents() {
  if (busy.value || dirty.value) return;
  const batchId = props.batch.id;
  saving.value = true;
  error.value = "";
  emit("busy", true);
  try {
    const result = await refreshImportComponents(batchId);
    if (props.batch.id === batchId) saved(result);
  } catch (e) {
    if (props.batch.id === batchId) {
      error.value = errorMessage(e);
      invalidate();
    }
  } finally {
    saving.value = false;
    emit("busy", false);
  }
}
async function check() {
  if (busy.value || dirty.value) return;
  const batchId = props.batch.id;
  const request = gate.begin();
  checking.value = true;
  error.value = "";
  emit("busy", true);
  try {
    const result = await precheckImport(batchId, request.signal);
    if (!request.current() || props.batch.id !== batchId) return;
    report.value = result;
    emit("prechecked", result);
    const first = result.rows.find(row => row.status === "blocked");
    if (!first && jingpu.value) view.value = "preview";
    if (first) {
      activeId.value = first.row_number;
      view.value = "edit";
      await nextTick();
      errorSummary.value?.focus();
    }
  } catch (e) {
    if (request.current()) {
      error.value = errorMessage(e);
      invalidate();
    }
  } finally {
    if (request.current()) {
      checking.value = false;
      emit("busy", false);
    }
  }
}
async function merge(keep = false) {
  const row = active.value;
  if (!row || busy.value || dirty.value) return;
  const id = props.batch.id;
  saving.value = true;
  emit("busy", true);
  error.value = "";
  try {
    if (keep) {
      await ElMessageBox.confirm(
        `保留 ${row.sku} 第${row.excel_row_number || row.row_number}行的资料和图片？其他同SKU行将标为不录入，原始记录仍保留。`,
        "选择保留的商品资料",
        {
          confirmButtonText: "保留此行",
          cancelButtonText: "返回核对",
          type: "warning"
        }
      );
    }
    const result = await (
      keep ? keepDuplicateImportRow : mergeIdenticalImportRows
    )(id, row.row_number, row.edit_version || 1);
    if (props.batch.id === id) saved(result);
  } catch (e) {
    if (e === "cancel" || e === "close") return;
    error.value = errorMessage(e);
    const status = (e as { response?: { status?: number } })?.response?.status;
    if (!status || status >= 500) {
      unknown.value = true;
      emit("uncertain");
    }
  } finally {
    saving.value = false;
    emit("busy", false);
  }
}
watch(
  () => props.batch,
  () => {
    gate.cancel();
    checking.value = false;
    dirty.value = false;
    emit("dirty", false);
    unknown.value = false;
    emit("busy", false);
    invalidate();
  },
  { flush: "sync" }
);
onBeforeUnmount(() => gate.cancel());
</script>

<template>
  <div class="import-workbench" aria-label="领星录入资料工作台">
    <div class="sc-toolbar">
      <SegmentedControl
        v-model="filter"
        :options="options"
        aria-label="录入问题筛选"
      />
      <div class="sc-actions">
        <el-button
          class="studio-ghost"
          :disabled="busy || dirty"
          @click="refreshComponents"
          >核对子品关系</el-button
        >
        <el-button
          class="studio-ghost"
          :disabled="busy || dirty"
          @click="emit('refresh')"
          >刷新真实状态</el-button
        >
        <el-button
          class="studio-primary"
          :disabled="busy || dirty"
          :loading="checking"
          @click="check"
          >{{ jingpu ? "查看录入参数" : "预检已保存资料" }}</el-button
        >
      </div>
    </div>
    <NoticeBar v-if="dirty" tone="warning"
      >当前修改尚未保存，请先保存资料或取消修改，再切换
      SKU、预检或确认录入。</NoticeBar
    >
    <el-alert
      v-if="error"
      :title="error"
      :type="unknown ? 'warning' : 'error'"
      :closable="false"
      role="alert"
    >
      <el-button v-if="unknown" text @click="emit('refresh')"
        >先刷新核对，不重复提交</el-button
      >
    </el-alert>
    <p v-if="report" class="sc-muted" role="status">{{ report.note }}</p>
    <p v-else class="sc-muted">
      {{
        jingpu
          ? "共用子品已合并，组合所需的新子品随父品一起录入。核对资料后可直接确认；录入参数可按需查看。"
          : "选择 SKU 查看错误并直接补填。保存后重新预检，再勾选通过的商品确认录入。"
      }}
    </p>
    <div class="import-workbench-grid">
      <aside class="import-sku-list" aria-label="SKU及错误清单">
        <EmptyState v-if="!visible.length" title="此筛选下没有商品" />
        <div
          v-for="row in visible"
          :key="row.row_number"
          class="import-sku-row"
          :class="{
            active: active?.row_number === row.row_number,
            invalid: state(row) === 'blocked'
          }"
        >
          <el-checkbox
            :model-value="selection.includes(row.row_number)"
            :disabled="
              busy ||
              dirty ||
              requiredBySelection(row) ||
              (!selection.includes(row.row_number) &&
                (!importRowAvailable(row) ||
                  finding(row)?.status === 'blocked'))
            "
            :aria-label="`选择${row.sku || '空SKU'}第${row.excel_row_number || row.row_number}行`"
            :title="
              requiredBySelection(row)
                ? '所选组合需要该子品，将随组合一起录入'
                : undefined
            "
            @change="emit('toggle', row, $event)"
          />
          <AssetImage :asset-id="row.image_asset_id" :alt="row.product_name" />
          <button
            type="button"
            class="import-sku-button"
            :disabled="busy || dirty"
            :aria-pressed="active?.row_number === row.row_number"
            @click="select(row)"
          >
            <strong>{{ row.sku || "待填写SKU" }}</strong>
            <span>{{ row.product_name }}</span>
            <span class="sc-muted"
              >{{ row.sheet_name }} · 第
              {{ row.excel_row_number || row.row_number }} 行 ·
              {{ label(row) }}</span
            >
            <span v-if="issues(row).length" class="sc-danger"
              >{{ issues(row).length }} 项问题 ·
              {{ issues(row)[0].message }}</span
            >
          </button>
        </div>
      </aside>
      <section
        v-if="active"
        class="import-inspector"
        :aria-label="`${active.sku}资料及预览`"
      >
        <div class="sc-toolbar">
          <div>
            <strong>{{ active.sku || "待填写SKU" }}</strong>
            <p>{{ active.product_name }}</p>
          </div>
          <el-tag :type="state(active) === 'blocked' ? 'warning' : 'info'">{{
            label(active)
          }}</el-tag>
        </div>
        <div
          v-if="issues(active).length"
          ref="errorSummary"
          class="import-issues"
          role="alert"
          tabindex="-1"
          aria-label="当前SKU待修正问题"
        >
          <strong>需要修正 {{ issues(active).length }} 项</strong>
          <ul>
            <li v-for="(issue, index) in issues(active)" :key="index">
              <button
                v-if="active.can_edit && issue.fields.length"
                type="button"
                :disabled="busy || !active.can_edit || !issue.fields.length"
                @click="focusIssue(issue)"
              >
                {{ issue.message }}
              </button>
              <span v-else>{{ issue.message }}</span>
            </li>
          </ul>
          <el-button
            v-if="
              active.errors.includes('Duplicate SKU in workbook') &&
              active.can_edit
            "
            class="studio-ghost"
            :disabled="busy || dirty"
            @click="merge()"
            >保留此行，合并资料和图片完全相同的重复行</el-button
          >
          <el-button
            v-if="
              jingpu &&
              active.can_edit &&
              active.errors.some(error => error.includes('重复SKU'))
            "
            class="studio-ghost"
            :disabled="busy || dirty"
            @click="merge(true)"
            >保留此行，其他同SKU行不录入</el-button
          >
        </div>
        <details v-if="active.warnings?.length" class="sc-muted">
          <summary>原表说明 · {{ active.warnings.length }} 项</summary>
          <p v-for="(note, index) in active.warnings" :key="index">
            {{ note }}
          </p>
        </details>
        <template v-if="active.reference">
          <NoticeBar tone="info" title="引用领星已有子品">
            只引用商品及数量，不重复创建，也不改写图片、供应商、成本或归属。
          </NoticeBar>
          <FactList>
            <FactItem label="SKU">{{ active.reference.sku }}</FactItem>
            <FactItem label="领星商品名称">{{
              active.reference.product_name
            }}</FactItem>
            <FactItem label="领星商品 ID">{{
              active.reference.product_id
            }}</FactItem>
            <FactItem label="所属组合">{{
              active.parent_skus?.join("、")
            }}</FactItem>
            <FactItem label="产品单价">{{
              active.reference.product_price == null
                ? "待核对"
                : `¥${active.reference.product_price}`
            }}</FactItem>
            <FactItem label="采购成本">{{
              active.reference.purchase_cost == null
                ? "待核对"
                : `¥${active.reference.purchase_cost}`
            }}</FactItem>
          </FactList>
          <p v-if="active.reference.cost_issue" class="sc-muted">
            {{ active.reference.cost_issue }}
          </p>
          <p class="sc-muted">
            组成及数量在组合父品中调整；正式录入前会再次核验。尺寸、净重和图片无需在此重复填写。
          </p>
        </template>
        <template v-else-if="active.result">
          <p>
            {{
              active.result.reason ||
              active.registration?.message ||
              "资料已确认，请查看实际录入进度。"
            }}
          </p>
          <dl v-if="active.registration?.steps?.length" class="sc-facts">
            <template v-for="step in active.registration.steps" :key="step.key"
              ><dt>{{ step.label }}</dt>
              <dd :class="{ 'sc-danger': step.status === 'failed' }">
                {{ step.message || step.status }}
              </dd></template
            >
          </dl>
          <el-button
            v-if="active.result.task_id"
            class="studio-primary"
            @click="emit('open', active.result.task_id)"
            >查看领星录入 / 修改资料</el-button
          >
        </template>
        <template v-else>
          <SegmentedControl
            v-model="view"
            :options="[
              { value: 'edit', label: '填写与修改' },
              {
                value: 'preview',
                label: '领星资料预览',
                disabled: dirty || busy
              }
            ]"
            aria-label="资料操作视图"
          />
          <ImportRowEditor
            v-if="view === 'edit' && active.can_edit"
            :key="`${batch.id}-${active.row_number}-${active.edit_version}-${editorEpoch}`"
            ref="editor"
            :batch-id="batch.id"
            :row="active"
            :rows="batch.rows"
            :categories="batch.category_options"
            :issues="issues(active)"
            @saved="saved"
            @dirty="changed"
            @busy="
              saving = $event;
              emit('busy', $event);
            "
            @cancel="
              changed(false);
              editorEpoch++;
            "
          />
          <div v-else class="import-request-preview">
            <p v-if="!planned" class="sc-muted">
              请先预检已保存资料，查看按实际默认值及单位转换生成的领星字段。未通过的字段不会生成可提交预览。
            </p>
            <template v-else>
              <div class="sc-actions">
                <AssetImage
                  v-for="id in planned.image_asset_ids"
                  :key="id"
                  :asset-id="id"
                  :alt="active.product_name"
                />
              </div>
              <dl class="sc-facts">
                <template v-for="[key, title] in previewFields" :key="key"
                  ><dt>{{ title }}</dt>
                  <dd>{{ displayValue(planned[key]) }}</dd></template
                >
              </dl>
              <p v-if="planned.role === 'combo'">
                组合成本按已核对的子品单价和数量核算；父品不创建供应商报价。
              </p>
              <el-table
                v-if="planned.components.length"
                :data="planned.components"
                class="studio-table"
                ><el-table-column
                  prop="sku"
                  label="采购子SKU"
                /><el-table-column
                  prop="quantity"
                  label="组合数量"
                /><el-table-column label="处理方式"
                  ><template #default="{ row }">{{
                    row.source === "existing" ? "引用已有子品" : "本批新建子品"
                  }}</template></el-table-column
                ></el-table
              >
              <p class="sc-muted">
                供应商
                ID、图片的领星地址会在实际录入时核定；未提供的子品尺寸不补成 0。
              </p>
            </template>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
.import-workbench {
  color: var(--ink-body);
  font-size: var(--text-base);
}
.import-workbench-grid {
  display: grid;
  grid-template-columns: minmax(260px, 0.8fr) minmax(0, 1.6fr);
  border: 1px solid var(--line);
  border-radius: var(--radius-card);
  margin-top: 16px;
  overflow: hidden;
}
.import-sku-list {
  max-height: 78dvh;
  overflow-y: auto;
  background: var(--surface-panel);
  border-right: 1px solid var(--line);
}
.import-sku-row {
  display: grid;
  grid-template-columns: 24px 64px minmax(0, 1fr);
  align-items: start;
  gap: 10px;
  padding: 16px;
  border-bottom: 1px solid var(--line);
}
.import-sku-row.active {
  background: var(--surface-sunken);
  box-shadow: inset 3px 0 var(--brand-600);
}
.import-sku-row.invalid:not(.active) {
  background: var(--warning-bg);
}
.import-sku-button {
  display: grid;
  gap: 6px;
  width: 100%;
  text-align: left;
  font: inherit;
  color: inherit;
  border: 0;
  padding: 0;
  background: transparent;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.import-sku-button:disabled {
  cursor: default;
}
.import-sku-button:focus-visible,
.import-issues button:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 3px;
}
.import-inspector {
  min-width: 0;
  padding: 20px;
  background: var(--surface-panel);
}
.import-inspector > .portal-segmented {
  margin: 16px 0;
}
.import-inspector :deep(.sc-import-row-fields) {
  max-height: none;
}
.import-issues {
  color: var(--danger-ink);
  background: var(--danger-bg);
  border-radius: var(--radius-control);
  padding: 16px;
  margin-bottom: 16px;
}
.import-issues button:not(.el-button) {
  text-align: left;
  color: inherit;
  font: inherit;
  background: transparent;
  border: 0;
  padding: 4px 0;
  text-decoration: underline;
  cursor: pointer;
}
.import-issues button:disabled {
  text-decoration: none;
  cursor: default;
}
.import-request-preview {
  padding-top: 16px;
  overflow-wrap: anywhere;
}
@media (max-width: 1000px) {
  .import-workbench-grid {
    grid-template-columns: 1fr;
  }
  .import-sku-list {
    max-height: 34dvh;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }
}
@media (max-width: 600px) {
  .import-inspector {
    padding: 14px;
  }
  .import-sku-row {
    grid-template-columns: 24px 48px minmax(0, 1fr);
    padding: 12px;
  }
}
</style>
