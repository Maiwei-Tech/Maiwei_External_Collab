<script setup lang="ts">
import {
  computed,
  onActivated,
  onBeforeUnmount,
  onDeactivated,
  onMounted,
  reactive,
  ref
} from "vue";
import { useRoute } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  createReturnsJobs,
  downloadReturnsReport,
  getReturnsJob,
  getReturnsJobs,
  getReturnsMeta,
  getReturnsRecipientOptions,
  getReturnsSettings,
  resumeReturnsJob,
  saveReturnsSettings,
  sendReturnsJob,
  type ReturnsJob,
  type ReturnsSettings
} from "@/api/amz-returns";

defineOptions({ name: "AmzReturns" });
const route = useRoute();
const lastMonth = new Date();
lastMonth.setDate(1);
lastMonth.setMonth(lastMonth.getMonth() - 1);
const previousMonth = `${lastMonth.getFullYear()}-${String(lastMonth.getMonth() + 1).padStart(2, "0")}`;
const filters = reactive({ month: previousMonth, shop: "", page: 1 });
const meta = ref({ admin: false, shops: [] as string[] });
const jobs = ref<ReturnsJob[]>([]);
const total = ref(0);
const loading = ref(false);
const busy = ref(false);
const error = ref("");
const detail = ref<ReturnsJob>();
const detailVisible = ref(false);
const detailLoading = ref(false);
const detailError = ref("");
const detailId = ref("");
const newVisible = ref(false);
const settingsVisible = ref(false);
const recipientOptions = ref<string[]>([]);
const loadingRecipients = ref(false);
const request = reactive({ month: previousMonth, shops: [] as string[] });
const settings = ref<ReturnsSettings>({
  shops: [],
  activation_month: previousMonth,
  send_enabled: false
});
const statusNames: Record<string, string> = {
  queued: "等待执行",
  running: "正在执行",
  waiting: "稍后自动继续",
  paused: "需要处理",
  ready: "报告已生成",
  partial: "部分分析待核对",
  no_data: "本月无退货",
  sent: "已发送",
  delivery_unknown: "发送结果未知"
};
const stageNames: Record<string, string> = {
  auth: "核对授权",
  report_create: "创建报表",
  report_poll: "等待报表",
  report_download: "下载报告",
  market: "核对销售站点",
  analyze: "逐条分析",
  build: "生成报告",
  delivery: "准备发送",
  sending: "发送消息"
};
const tones = (
  status: string
): "success" | "warning" | "danger" | "brand" | "neutral" =>
  ["ready", "sent", "no_data"].includes(status)
    ? "success"
    : ["paused", "delivery_unknown"].includes(status)
      ? "danger"
      : status === "partial"
        ? "warning"
        : ["running", "waiting"].includes(status)
          ? "brand"
          : "neutral";
const formatTime = (value?: string) =>
  value ? new Date(value).toLocaleString("zh-CN", { hour12: false }) : "—";
const progressText = computed(() => {
  const p = detail.value?.progress || {};
  const done = (p.done || 0) + (p.rule || 0) + (p.review || 0);
  const all = Object.entries(p).reduce(
    (n, [k, v]) => (k === "excluded" ? n : n + v),
    0
  );
  return `已处理 ${done} / ${all} 条；待人工确认 ${p.review || 0} 条；跨站排除 ${p.excluded || 0} 条`;
});
let timer: ReturnType<typeof setTimeout> | undefined;
let active = true;
let initialized = false;
let listSequence = 0;
let detailSequence = 0;
function messageOf(e: unknown) {
  return (
    (e as { response?: { data?: { detail?: string } } })?.response?.data
      ?.detail || "请求失败，请稍后重试"
  );
}
async function loadList(silent = false) {
  const seq = ++listSequence;
  if (!silent) loading.value = true;
  try {
    const data = await getReturnsJobs({
      ...filters,
      month: filters.month || undefined,
      shop: filters.shop || undefined
    });
    if (seq === listSequence && active) {
      jobs.value = data.items;
      total.value = data.total;
      error.value = "";
    }
  } catch (e) {
    if (seq === listSequence) error.value = messageOf(e);
  } finally {
    if (seq === listSequence) loading.value = false;
  }
}
async function refreshDetail() {
  const seq = ++detailSequence;
  const id = detailId.value;
  if (!id) return;
  try {
    const data = await getReturnsJob(id);
    if (seq === detailSequence && id === detailId.value && active) {
      detail.value = data;
      detailError.value = "";
    }
  } catch (e) {
    if (seq === detailSequence) detailError.value = messageOf(e);
  } finally {
    if (seq === detailSequence) detailLoading.value = false;
  }
}
async function openDetail(id: string) {
  detail.value = undefined;
  detailId.value = id;
  detailVisible.value = true;
  detailLoading.value = true;
  await refreshDetail();
}
function closeDetail() {
  detailId.value = "";
  ++detailSequence;
}
function schedule() {
  clearTimeout(timer);
  if (!active) return;
  timer = setTimeout(async () => {
    if (active && !document.hidden) {
      await loadList(true);
      if (detailVisible.value) await refreshDetail();
    }
    schedule();
  }, 15000);
}
async function search() {
  filters.page = 1;
  await loadList();
}
async function create() {
  if (!request.month || !request.shops.length) {
    ElMessage.warning("请选择月份和店铺");
    return;
  }
  busy.value = true;
  try {
    await createReturnsJobs(request);
    newVisible.value = false;
    filters.month = request.month;
    filters.shop = "";
    await search();
    ElMessage.success("已加入队列，同店同月已有任务会直接复用");
  } catch (e) {
    ElMessage.error(messageOf(e));
  } finally {
    busy.value = false;
  }
}
async function openSettings() {
  busy.value = true;
  try {
    settings.value = await getReturnsSettings();
    recipientOptions.value = [];
    settingsVisible.value = true;
  } catch (e) {
    ElMessage.error(messageOf(e));
  } finally {
    busy.value = false;
  }
}
async function loadRecipients(open: boolean) {
  if (!open || loadingRecipients.value) return;
  loadingRecipients.value = true;
  try {
    recipientOptions.value = (await getReturnsRecipientOptions()).names;
  } catch (e) {
    recipientOptions.value = [];
    ElMessage.error(messageOf(e));
  } finally {
    loadingRecipients.value = false;
  }
}
async function saveSettings() {
  busy.value = true;
  try {
    settings.value = await saveReturnsSettings(settings.value);
    settingsVisible.value = false;
    ElMessage.success("配置已保存");
  } catch (e) {
    ElMessage.error(messageOf(e));
  } finally {
    busy.value = false;
  }
}
async function resume() {
  if (!detail.value) return;
  busy.value = true;
  try {
    await resumeReturnsJob(detail.value.id);
    await refreshDetail();
    await loadList(true);
  } catch (e) {
    ElMessage.error(messageOf(e));
  } finally {
    busy.value = false;
  }
}
async function send() {
  if (!detail.value) return;
  const partial = detail.value.status === "partial";
  try {
    await ElMessageBox.confirm(
      `将通过演示人员049的智能助手发送给 ${detail.value.recipient?.names?.join("、") || detail.value.recipient?.person || "未配置收件人"}。${partial ? "本报告包含待人工确认的记录，将明确标注为部分分析。" : "请先核对本页商品内容和收件人。"}`,
      partial ? "确认发送部分分析" : "确认发送报告",
      {
        confirmButtonText: "确认发送",
        cancelButtonText: "取消",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  busy.value = true;
  try {
    await sendReturnsJob(detail.value.id, partial);
    await refreshDetail();
    await loadList(true);
  } catch (e) {
    ElMessage.error(messageOf(e));
  } finally {
    busy.value = false;
  }
}
async function download() {
  if (!detail.value) return;
  busy.value = true;
  try {
    const blob = await downloadReturnsReport(detail.value.id);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${detail.value.shop}-${detail.value.month}-退货分析.md`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    ElMessage.error(messageOf(e));
  } finally {
    busy.value = false;
  }
}
onMounted(async () => {
  try {
    meta.value = await getReturnsMeta();
    await loadList();
    if (typeof route.query.job === "string") await openDetail(route.query.job);
  } catch (e) {
    error.value = messageOf(e);
  }
  initialized = true;
  schedule();
});
onActivated(() => {
  active = true;
  if (initialized) {
    void loadList(true);
    schedule();
  }
});
onDeactivated(() => {
  active = false;
  clearTimeout(timer);
});
onBeforeUnmount(() => {
  active = false;
  clearTimeout(timer);
  ++listSequence;
  ++detailSequence;
});
</script>

<template>
  <div class="returns-page">
    <PageHeader
      title="月度退货分析"
      icon="ri/file-list-3-line"
      subtitle="按退回仓库日期统计 · UK / AU / DE"
    >
      <el-button v-if="meta.admin" :disabled="busy" @click="openSettings"
        >任务配置</el-button
      >
      <el-button v-if="meta.admin" type="primary" @click="newVisible = true"
        >补跑月份</el-button
      >
    </PageHeader>
    <NoticeBar
      tone="info"
      title="退货件数不等于退货率"
      description="统计以站点当地完整月份为准。AI 归纳需结合原始留言核对，未完成记录会保留并单独标注。"
    />
    <NoticeBar v-if="error" tone="danger" :title="error" />
    <SectionCard title="月度报告" flush>
      <div class="returns-filters">
        <el-date-picker
          v-model="filters.month"
          type="month"
          value-format="YYYY-MM"
          placeholder="全部月份"
          aria-label="筛选月份"
          @change="search"
        />
        <el-select
          v-model="filters.shop"
          clearable
          filterable
          placeholder="全部可见店铺"
          aria-label="筛选店铺"
          @change="search"
        >
          <el-option
            v-for="shop in meta.shops"
            :key="shop"
            :value="shop"
            :label="shop"
          />
        </el-select>
        <el-button :loading="loading" @click="loadList()">刷新</el-button>
      </div>
      <el-table
        v-loading="loading"
        :data="jobs"
        class="studio-table"
        empty-text="当前条件下没有报告；管理员可补跑已结束月份。"
      >
        <el-table-column prop="shop" label="店铺" min-width="115" />
        <el-table-column prop="month" label="月份" width="100" />
        <el-table-column label="状态" min-width="155"
          ><template #default="{ row }"
            ><StatusBadge :tone="tones(row.status)">{{
              statusNames[row.status] || row.status
            }}</StatusBadge></template
          ></el-table-column
        >
        <el-table-column label="进展" min-width="270"
          ><template #default="{ row }"
            ><div>{{ row.message }}</div>
            <small v-if="row.status === 'waiting'"
              >预计继续：{{ formatTime(row.next_run_at) }}</small
            ></template
          ></el-table-column
        >
        <el-table-column label="退货件数" width="100"
          ><template #default="{ row }">{{
            row.summary.units ?? "—"
          }}</template></el-table-column
        >
        <el-table-column label="更新时间" min-width="175"
          ><template #default="{ row }">{{
            formatTime(row.updated_at)
          }}</template></el-table-column
        >
        <el-table-column label="操作" fixed="right" width="90"
          ><template #default="{ row }"
            ><el-button link type="primary" @click="openDetail(row.id)"
              >查看</el-button
            ></template
          ></el-table-column
        >
      </el-table>
      <div class="returns-pagination">
        <el-pagination
          v-model:current-page="filters.page"
          :page-size="20"
          :total="total"
          layout="total, prev, pager, next"
          @current-change="loadList()"
        />
      </div>
    </SectionCard>

    <el-drawer
      v-model="newVisible"
      title="补跑月度分析"
      class="studio-drawer"
      size="min(520px, 100vw)"
    >
      <NoticeBar
        title="将加入后台队列"
        description="请选择已结束月份。重复提交不会重复生成；定时任务管理中的“断点执行”需已启用。"
      />
      <el-form
        label-position="top"
        class="returns-form"
        @submit.prevent="create"
      >
        <el-form-item label="分析月份"
          ><el-date-picker
            v-model="request.month"
            type="month"
            value-format="YYYY-MM"
            :clearable="false"
        /></el-form-item>
        <el-form-item label="店铺">
          <div class="returns-shop-actions">
            <el-button
              class="studio-ghost"
              :disabled="busy || !meta.shops.length"
              @click="request.shops = [...meta.shops]"
              >全选授权正常店铺</el-button
            >
            <el-button
              class="studio-ghost"
              :disabled="busy || !request.shops.length"
              @click="request.shops = []"
              >清空</el-button
            >
            <span aria-live="polite">已选 {{ request.shops.length }} 家</span>
          </div>
          <el-select
            v-model="request.shops"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            :max-collapse-tags="2"
            placeholder="选择店铺"
            aria-label="店铺"
          >
            <el-option
              v-for="shop in meta.shops"
              :key="shop"
              :value="shop"
              :label="shop"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer
        ><el-button @click="newVisible = false">取消</el-button
        ><el-button type="primary" :loading="busy" @click="create"
          >加入队列</el-button
        ></template
      >
    </el-drawer>

    <el-drawer
      v-model="settingsVisible"
      title="任务配置"
      class="studio-drawer"
      size="min(560px, 100vw)"
    >
      <NoticeBar
        tone="info"
        title="每月 3 日 09:00 创建上月任务"
        description="执行时间和启停在“定时任务”管理页调整。此处配置店铺范围、首个分析月份及发送总开关。"
      />
      <el-form label-position="top" class="returns-form">
        <el-form-item label="自动分析店铺">
          <div class="returns-shop-actions">
            <el-button
              class="studio-ghost"
              :disabled="busy || !meta.shops.length"
              @click="settings.shops = [...meta.shops]"
              >全选授权正常店铺</el-button
            >
            <el-button
              class="studio-ghost"
              :disabled="busy || !settings.shops.length"
              @click="settings.shops = []"
              >清空</el-button
            >
            <span aria-live="polite">已选 {{ settings.shops.length }} 家</span>
          </div>
          <el-select
            v-model="settings.shops"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            :max-collapse-tags="2"
            placeholder="选择自动分析店铺"
            aria-label="自动分析店铺"
          >
            <el-option
              v-for="shop in meta.shops"
              :key="shop"
              :value="shop"
              :label="shop"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="首个分析月份"
          ><el-date-picker
            v-model="settings.activation_month"
            type="month"
            value-format="YYYY-MM"
            :clearable="false"
        /></el-form-item>
        <el-form-item
          v-if="settings.digital_recipients"
          label="“数字化”运营的收件人"
        >
          <el-select
            v-model="settings.digital_recipients"
            multiple
            filterable
            :loading="loadingRecipients"
            placeholder="选择收件员工"
            aria-label="数字化运营的收件人"
            @visible-change="loadRecipients"
          >
            <el-option
              v-for="name in recipientOptions"
              :key="name"
              :value="name"
              :label="name"
            />
          </el-select>
          <small>店铺运营为“数字化”时分别私发给所选员工；留空则不发送。</small>
        </el-form-item>
        <el-form-item label="生成完整报告后自动发送"
          ><el-switch
            v-model="settings.send_enabled"
            active-text="允许发送"
            inactive-text="仅生成报告"
        /></el-form-item>
      </el-form>
      <NoticeBar
        tone="info"
        title="通过演示人员049的智能助手发送"
        description="按店铺匹配负责运营的飞书账号；完整报告生成后自动发送，部分分析需在详情中确认。"
      />
      <p>
        发送总开关同时控制自动和手动发送。部分分析始终需要管理员阅读后单独确认。
      </p>
      <template #footer
        ><el-button @click="settingsVisible = false">取消</el-button
        ><el-button type="primary" :loading="busy" @click="saveSettings"
          >保存配置</el-button
        ></template
      >
    </el-drawer>

    <el-drawer
      v-model="detailVisible"
      :title="detail ? `${detail.shop} · ${detail.month}` : '任务详情'"
      class="studio-drawer"
      size="min(1080px, 100vw)"
      @closed="closeDetail"
    >
      <div v-loading="detailLoading" class="returns-detail">
        <NoticeBar v-if="detailError" tone="danger" :title="detailError" />
        <template v-if="detail">
          <div class="returns-detail-head">
            <StatusBadge :tone="tones(detail.status)">{{
              statusNames[detail.status] || detail.status
            }}</StatusBadge
            ><span>{{ stageNames[detail.stage] }}</span>
          </div>
          <p>{{ detail.message }}</p>
          <p>{{ progressText }}</p>
          <NoticeBar
            v-if="!detail.data_complete"
            title="数据尚未完整"
            description="等待报表或销售站点核对完成，当前不能形成完整结论，也不会发送通知。"
          />
          <NoticeBar
            v-else-if="detail.summary.review"
            title="部分记录待人工确认"
            :description="`${detail.summary.review} 条（${detail.summary.review_units || 0} 件）AI 结果未通过校验，保留原文并暂按退货原因选项统计；不能当作完整 AI 结论。`"
          />
          <NoticeBar
            v-if="detail.status === 'delivery_unknown'"
            tone="danger"
            title="请核对飞书实际消息"
            description="发送连接中断后可能已经送达，系统禁止自动重发。"
          />
          <p>
            收件运营：
            <template v-if="detail.stage === 'auth'">待读取运营信息</template>
            <template v-else-if="detail.recipient?.person === '数字化'">
              数字化；飞书收件人：{{
                detail.recipient.names?.join("、") || "未配置"
              }}
              <span
                v-if="
                  detail.recipient.names?.length && !detail.recipient.configured
                "
              >
                （账号待核对）
              </span>
            </template>
            <template v-else>
              {{ detail.recipient?.person || "未配置"
              }}{{
                detail.recipient?.configured ? "" : "（尚未匹配有效飞书账号）"
              }}
            </template>
          </p>
          <template v-if="detail.report">
            <p>{{ detail.report.method }}</p>
            <SectionCard
              title="商品汇总"
              :subtitle="`${detail.summary.units} 件 · ${detail.summary.asins} 个商品`"
              flush
            >
              <el-table :data="detail.report.products" class="studio-table">
                <el-table-column prop="asin" label="ASIN" width="115" />
                <el-table-column
                  prop="product_name"
                  label="商品"
                  min-width="145"
                >
                  <template #default="{ row }">
                    <div>{{ row.product_name }}</div>
                    <details
                      v-if="
                        row.product_name_original &&
                        row.product_name_original !== row.product_name
                      "
                    >
                      <summary>原文商品名</summary>
                      <div class="returns-evidence">
                        {{ row.product_name_original }}
                      </div>
                    </details>
                  </template>
                </el-table-column>
                <el-table-column prop="quantity" label="件数" width="65" />
                <el-table-column
                  prop="problem"
                  label="退货原因与证据"
                  min-width="260"
                  ><template #default="{ row }"
                    ><div class="returns-evidence">
                      {{ row.problem }}
                    </div></template
                  ></el-table-column
                >
                <el-table-column
                  prop="action"
                  label="待核实建议"
                  min-width="220"
                  ><template #default="{ row }"
                    ><div class="returns-evidence">
                      {{ row.action }}
                    </div></template
                  ></el-table-column
                >
              </el-table>
            </SectionCard>
            <SectionCard title="逐条证据" flush>
              <el-table
                :data="detail.report.rows"
                class="studio-table"
                max-height="480"
              >
                <el-table-column prop="asin" label="ASIN" width="115" />
                <el-table-column label="依据" width="115"
                  ><template #default="{ row }">{{
                    row.analysis_status === "ai"
                      ? "AI 已校验"
                      : row.analysis_status === "rule"
                        ? "无留言·规则"
                        : "待人工确认"
                  }}</template></el-table-column
                >
                <el-table-column
                  prop="customer_comment"
                  label="原始留言（已脱敏）"
                  min-width="240"
                />
                <el-table-column
                  prop="comment_cn"
                  label="中文整理"
                  min-width="240"
                />
                <el-table-column
                  prop="evidence_quote"
                  label="原文引用"
                  min-width="180"
                />
              </el-table>
            </SectionCard>
          </template>
        </template>
      </div>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button v-if="detail?.report" :loading="busy" @click="download"
          >下载报告</el-button
        >
        <el-button
          v-if="meta.admin && detail?.status === 'paused'"
          type="primary"
          :loading="busy"
          @click="resume"
          >修复后继续</el-button
        >
        <el-button
          v-if="
            meta.admin &&
            detail &&
            ['ready', 'partial'].includes(detail.status) &&
            !detail.previous_delivery
          "
          type="primary"
          :loading="busy"
          :disabled="!detail.recipient?.configured"
          @click="send"
          >{{
            detail.status === "partial" ? "确认并发送部分分析" : "发送给运营"
          }}</el-button
        >
      </template>
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.returns-page {
  display: grid;
  gap: 16px;
  font-size: var(--text-reading);
  color: var(--ink-strong);
}

.returns-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px;
}

.returns-filters :deep(.el-select) {
  width: 220px;
}

.returns-pagination {
  display: flex;
  justify-content: flex-end;
  padding: 16px;
  overflow-x: auto;
}

.returns-form {
  margin-top: 24px;
}

.returns-shop-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  width: 100%;
  margin-bottom: 8px;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.returns-shop-actions .el-button + .el-button {
  margin-left: 0;
}

.returns-detail {
  display: grid;
  gap: 16px;
  min-height: 120px;
  font-size: var(--text-reading);
}

.returns-detail p {
  margin: 0;
  line-height: 1.7;
}

.returns-detail-head {
  display: flex;
  gap: 12px;
  align-items: center;
}

.returns-evidence {
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}

small {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
</style>
