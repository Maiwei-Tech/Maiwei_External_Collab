<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import {
  getSubmissions,
  getSubmissionDetail,
  lookupSubmissionNumber,
  downloadSubmissionFile,
  type SubmissionRecord,
  type SubmissionDetail,
  type SubmissionFilters
} from "@/api/shipping-approval-history";

const sources = [
  { value: "tracking", label: "备货跟踪" },
  { value: "merchandising", label: "店铺经营复盘" },
  { value: "restock", label: "产品经营 / 详情" },
  { value: "stock_check", label: "批量库存查询" }
];
const statuses = {
  succeeded: { label: "已创建审批", tone: "success" },
  unknown: { label: "尚未确认是否创建", tone: "warning" },
  submitting: { label: "提交中", tone: "warning" },
  upload_failed: { label: "附件上传失败", tone: "danger" },
  create_failed: { label: "飞书拒绝创建", tone: "danger" }
} as const;
const lanes: Record<string, string> = {
  AIR: "空派",
  SEA: "海派",
  TRUCK: "卡航"
};
const source = ref("");
const status = ref("");
const keyword = ref("");
const dates = ref<string[]>([]);
const rows = ref<SubmissionRecord[]>([]);
const total = ref(0);
const page = ref(1);
const loading = ref(false);
const error = ref("");
const downloadError = ref("");
const downloading = ref("");
const readingNumber = ref("");
const expanded = ref<string[]>([]);
const details = ref<Record<string, SubmissionDetail>>({});
const detailErrors = ref<Record<string, string>>({});
const detailLoading = ref<Record<string, boolean>>({});
let applied: SubmissionFilters = {};
let generation = 0;
const key = (row: SubmissionRecord) => `${row.kind}:${row.record_id}`;
const timestamp = (value: string) => value.replace("T", " ").slice(0, 19);
const sourceLabel = (value: string) =>
  sources.find(s => s.value === value)?.label || value;

async function errorMessage(e: any) {
  let data = e?.response?.data;
  if (data instanceof Blob) {
    try {
      data = JSON.parse(await data.text());
    } catch {
      data = null;
    }
  }
  return typeof data?.detail === "string"
    ? data.detail
    : "读取未完成，请稍后重试";
}
async function load(targetPage = 1, filters = applied) {
  const request = ++generation;
  loading.value = true;
  error.value = "";
  downloadError.value = "";
  expanded.value = [];
  details.value = {};
  detailErrors.value = {};
  detailLoading.value = {};
  try {
    const result = await getSubmissions({
      ...filters,
      page: targetPage,
      page_size: 20
    });
    if (request !== generation) return;
    rows.value = result.items;
    total.value = result.total;
    page.value = result.page;
    applied = { ...filters };
  } catch (e) {
    const message = await errorMessage(e);
    if (request === generation) error.value = message;
  } finally {
    if (request === generation) loading.value = false;
  }
}
function search() {
  void load(1, {
    source: source.value || undefined,
    status: status.value || undefined,
    keyword: keyword.value.trim() || undefined,
    start_date: dates.value?.[0],
    end_date: dates.value?.[1]
  });
}
async function loadDetail(row: SubmissionRecord) {
  const id = key(row);
  if (detailLoading.value[id] || details.value[id]) return;
  const request = generation;
  detailLoading.value[id] = true;
  detailErrors.value[id] = "";
  try {
    const result = await getSubmissionDetail(row);
    if (request === generation) details.value[id] = result;
  } catch (e) {
    const message = await errorMessage(e);
    if (request === generation) detailErrors.value[id] = message;
  } finally {
    if (request === generation) detailLoading.value[id] = false;
  }
}
function expand(row: SubmissionRecord, openRows: SubmissionRecord[]) {
  expanded.value = openRows.map(key);
  if (expanded.value.includes(key(row))) void loadDetail(row);
}
function toggleDetail(row: SubmissionRecord) {
  const id = key(row);
  if (expanded.value.includes(id))
    expanded.value = expanded.value.filter(value => value !== id);
  else {
    expanded.value = [...expanded.value, id];
    void loadDetail(row);
  }
}
async function readNumber(row: SubmissionRecord) {
  if (readingNumber.value) return;
  const id = key(row);
  const request = generation;
  readingNumber.value = id;
  try {
    const { serial_number } = await lookupSubmissionNumber(row);
    if (generation !== request) return;
    row.serial_number = serial_number;
    if (details.value[id]) details.value[id].serial_number = serial_number;
    ElMessage.success(`飞书审批编号 ${serial_number}`);
  } catch (e) {
    if (generation === request) ElMessage.warning(await errorMessage(e));
  } finally {
    readingNumber.value = "";
  }
}
async function download(row: SubmissionRecord) {
  if (downloading.value) return;
  downloading.value = key(row);
  downloadError.value = "";
  try {
    await downloadSubmissionFile(row);
  } catch (e) {
    downloadError.value = await errorMessage(e);
  } finally {
    downloading.value = "";
  }
}
onMounted(() => load());
onBeforeUnmount(() => {
  generation++;
});
</script>

<template>
  <div class="submission-records">
    <NoticeBar
      v-if="error"
      tone="danger"
      :title="error"
      description="记录未刷新，原显示结果暂不可操作，请重新查询。"
    />
    <NoticeBar v-if="downloadError" tone="danger" :title="downloadError" />
    <SectionCard
      title="审批提交记录"
      subtitle="谁提交了哪张计划、提交结果及原附件"
      flush
    >
      <div class="record-filters">
        <el-input
          v-model="keyword"
          class="keyword"
          clearable
          maxlength="100"
          aria-label="搜索提交记录"
          placeholder="姓名 / 店铺 / 审批编号 / 回执"
          @keyup.enter="search"
        />
        <el-select
          v-model="source"
          class="source"
          clearable
          placeholder="全部入口"
          aria-label="来源入口"
        >
          <el-option
            v-for="s in sources"
            :key="s.value"
            :label="s.label"
            :value="s.value"
          />
        </el-select>
        <el-select
          v-model="status"
          class="status"
          clearable
          placeholder="全部提交结果"
          aria-label="提交结果"
        >
          <el-option
            v-for="(s, value) in statuses"
            :key="value"
            :label="s.label"
            :value="value"
          />
        </el-select>
        <el-date-picker
          v-model="dates"
          type="daterange"
          value-format="YYYY-MM-DD"
          start-placeholder="更新开始日期"
          end-placeholder="结束日期"
          range-separator="至"
          class="date-range"
        />
        <el-button class="studio-ghost" :loading="loading" @click="search"
          >查询</el-button
        >
      </div>
      <div v-loading="loading" :inert="loading || !!error" :aria-busy="loading">
        <el-table
          :data="rows"
          :row-key="key"
          :expand-row-keys="expanded"
          class="studio-table"
          max-height="440"
          @expand-change="expand"
        >
          <el-table-column type="expand" width="44">
            <template #default="{ row }">
              <div class="record-detail">
                <p v-if="detailLoading[key(row)]" role="status">
                  正在读取留档详情…
                </p>
                <template v-else-if="detailErrors[key(row)]">
                  <NoticeBar tone="danger" :title="detailErrors[key(row)]" />
                  <el-button class="studio-ghost" @click="loadDetail(row)"
                    >重新读取详情</el-button
                  >
                </template>
                <template v-else-if="details[key(row)]">
                  <FactList>
                    <FactItem label="审批流程">{{
                      details[key(row)].approval_name || "未留存"
                    }}</FactItem>
                    <FactItem label="发起人 / 部门"
                      >{{ details[key(row)].applicant }} ·
                      {{ details[key(row)].department_name || "未留存" }}（账号
                      #{{ row.owner_id }}）</FactItem
                    >
                    <FactItem label="请求编号">{{ row.request_id }}</FactItem>
                    <FactItem label="飞书审批编号">{{
                      row.serial_number || "尚无已确认编号"
                    }}</FactItem>
                    <FactItem label="审批实例号">{{
                      details[key(row)].instance_code || "尚无已确认回执"
                    }}</FactItem>
                    <FactItem label="原批次 / 记录ID">{{
                      details[key(row)].batch_id || details[key(row)].ticket_id
                    }}</FactItem>
                    <FactItem label="原计划附件">{{ row.file_name }}</FactItem>
                    <FactItem label="文件 SHA256">{{
                      details[key(row)].file_hash ||
                      "历史记录未留存，下载时仍核验原票附件"
                    }}</FactItem>
                    <FactItem label="国家 / 数量"
                      >{{ details[key(row)].country || "—" }} ·
                      {{ details[key(row)].quantity ?? "—" }} 件</FactItem
                    >
                    <FactItem label="产品属性"
                      >{{ details[key(row)].product_attribute || "—" }} ·
                      带电：{{ details[key(row)].battery || "—" }}</FactItem
                    >
                    <FactItem label="运输要求"
                      >{{
                        details[key(row)].transport_preference_label ||
                        details[key(row)].transport_preference ||
                        "—"
                      }}；{{
                        details[key(row)].requirements || "无补充要求"
                      }}</FactItem
                    >
                    <FactItem label="ERP 备注">{{
                      details[key(row)].note || "无"
                    }}</FactItem>
                    <FactItem v-if="details[key(row)].transfer_note" label="备注说明">{{ details[key(row)].transfer_note }}</FactItem>
                    <FactItem
                      v-if="
                        row.status === 'unknown' || row.status === 'submitting'
                      "
                      label="下一步"
                      >请发起人回到原发货计划，点击“查询原提交结果”。在收到飞书回执前，暂勿手动新建同一票。</FactItem
                    >
                    <FactItem
                      v-if="
                        row.status !== 'succeeded' && details[key(row)].feedback
                      "
                      label="提交反馈"
                      >{{ details[key(row)].feedback }}</FactItem
                    >
                    <FactItem
                      v-if="
                        details[key(row)].ledger_status ||
                        details[key(row)].ledger_error
                      "
                      label="备货台账回写"
                    >
                      {{
                        details[key(row)].ledger_error ||
                        {
                          SUBMITTED: "已回写审批号",
                          SENT_UNABSORBED: "已发出，待库存吸收",
                          ABSORBED: "库存已吸收"
                        }[details[key(row)].ledger_status || ""] ||
                        details[key(row)].ledger_status
                      }}
                    </FactItem>
                  </FactList>
                  <el-table
                    v-if="details[key(row)].lines.length"
                    :data="details[key(row)].lines"
                    class="studio-table detail-lines"
                    max-height="260"
                  >
                    <el-table-column prop="sku" label="SKU" min-width="130" />
                    <el-table-column prop="msku" label="MSKU" min-width="160" />
                    <el-table-column prop="name" label="品名" min-width="160" />
                    <el-table-column
                      prop="quantity"
                      label="数量"
                      width="90"
                      align="right"
                    />
                  </el-table>
                  <p v-else class="detail-note">
                    历史记录未留存商品明细，可下载原计划附件核对。
                  </p>
                </template>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="最后更新" width="155"
            ><template #default="{ row }">{{
              timestamp(row.updated_at)
            }}</template></el-table-column
          >
          <el-table-column prop="applicant" label="提交人" width="90" />
          <el-table-column label="来源入口" width="120"
            ><template #default="{ row }">{{
              sourceLabel(row.source)
            }}</template></el-table-column
          >
          <el-table-column label="发货计划" min-width="155"
            ><template #default="{ row }">
              <strong>{{ row.store }}</strong>
              <p class="plan-meta">
                {{ row.ship_date }} · {{ lanes[row.lane] || row.lane }}
              </p>
            </template></el-table-column
          >
          <el-table-column label="飞书审批编号" min-width="165">
            <template #default="{ row }">
              <strong v-if="row.serial_number">{{ row.serial_number }}</strong>
              <el-button
                v-else-if="row.status === 'succeeded' && row.instance_code"
                text
                :loading="readingNumber === key(row)"
                :disabled="!!readingNumber"
                @click="readNumber(row)"
                >查询编号</el-button
              >
              <span v-else>{{
                row.status.endsWith("failed") ? "未创建" : "尚无回执"
              }}</span>
            </template>
          </el-table-column>
          <el-table-column label="提交结果" width="145"
            ><template #default="{ row }">
              <StatusBadge :tone="statuses[row.status]?.tone || 'neutral'">{{
                statuses[row.status]?.label || row.status
              }}</StatusBadge>
            </template></el-table-column
          >
          <el-table-column
            label="操作"
            width="145"
            align="left"
            header-align="left"
            class-name="actions-column"
            ><template #default="{ row }">
              <el-button
                text
                :aria-expanded="expanded.includes(key(row))"
                @click="toggleDetail(row)"
                >{{ expanded.includes(key(row)) ? "收起" : "详情" }}</el-button
              >
              <el-button
                text
                :loading="downloading === key(row)"
                :disabled="!!downloading"
                @click="download(row)"
                >下载</el-button
              >
            </template></el-table-column
          >
          <template #empty
            ><EmptyState
              :title="
                error
                  ? '提交记录读取失败'
                  : loading
                    ? '正在读取提交记录'
                    : '暂无符合条件的提交记录'
              "
          /></template>
        </el-table>
        <div class="record-pagination">
          <el-pagination
            :current-page="page"
            :page-size="20"
            :total="total"
            layout="total, prev, pager, next"
            :pager-count="5"
            @current-change="load($event)"
          />
        </div>
      </div>
      <template #footer>
        <span class="record-help"
          >每张计划显示最新提交结果，创建成功不等于审批通过；预览和下载不计入。日期按最后更新时间查询。</span
        >
      </template>
    </SectionCard>
  </div>
</template>

<style scoped lang="scss">
.submission-records {
  display: grid;
  gap: 16px;
  min-width: 0;
}
.record-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px;
}
.keyword {
  width: 240px;
}
.source {
  width: 180px;
}
.status {
  width: 160px;
}
.record-filters :deep(.date-range) {
  flex: 0 1 280px;
  width: 280px;
}
.record-detail {
  padding: 20px;
  color: var(--ink-body);
  font-size: var(--text-reading);
}
.detail-lines {
  margin-top: 20px;
}
.plan-meta,
.detail-note,
.record-help {
  margin: 6px 0 0;
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.record-pagination {
  display: flex;
  justify-content: flex-end;
  overflow-x: auto;
  padding: 16px;
}
:deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
:deep(.el-table .el-button.is-text) {
  color: var(--ink-muted);
}
:deep(.actions-column .el-button.is-text) {
  padding-inline: 0;
  border: 0;
}
:deep(.actions-column .el-button + .el-button) {
  margin-left: 16px;
}
@media (max-width: 640px) {
  .record-filters > * {
    max-width: 100%;
  }
  .record-pagination {
    justify-content: flex-start;
  }
}
</style>
