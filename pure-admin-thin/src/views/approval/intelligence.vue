<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import PageHeader from "@/components/portal/PageHeader.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  listHistory,
  getHistory,
  evaluateHistory,
  importHistory,
  getHistoryOwners,
  getHistorySignals,
  saveHistoryContext,
  createHistoryFollowup,
  resolveHistoryFollowup,
  type HistoryList,
  type HistoryDetail,
  type HistoryCase,
  type Followup,
  type HistorySignal
} from "@/api/approval-intelligence";

defineOptions({ name: "ApprovalIntelligence" });
const data = ref<HistoryList>({
  items: [],
  total: 0,
  scenes: [],
  reviews: 0,
  open_followups: 0
});
const detail = ref<HistoryDetail | null>(null);
const loading = ref(false),
  detailLoading = ref(false),
  evaluating = ref(false),
  importing = ref(false);
const error = ref(""),
  detailError = ref(""),
  page = ref(1),
  q = ref(""),
  workflow = ref(""),
  scene = ref("");
const drawer = ref(false),
  selected = ref(""),
  fileInput = ref<HTMLInputElement | null>(null);
const owners = ref<{ id: number; name: string }[]>([]);
const signals = ref<HistorySignal[]>([]);
const owner = ref<number>(),
  question = ref(""),
  saving = ref(false);
const evidence = ref<Record<number, string>>({});
const contextNote = ref("");
const batchSelection = ref<string[]>([]),
  batchRunning = ref(false),
  stopBatch = ref(false);
const batchNote = ref("");
async function evaluateBatch() {
  const serials = [...batchSelection.value];
  if (!serials.length || batchRunning.value) return;
  batchRunning.value = true;
  stopBatch.value = false;
  let completed = 0,
    skipped = 0,
    stoppedByError = "";
  for (const serial of serials) {
    if (stopBatch.value) break;
    batchNote.value = `正在评价${serial}；本批${serials.length}条，已生成${completed}条，已有有效评价跳过${skipped}条。请保持页面打开。`;
    try {
      const item = await getHistory(serial);
      if (item.review?.current) skipped++;
      else {
        await evaluateHistory(serial);
        completed++;
      }
    } catch (e) {
      stoppedByError = `${serial}：${message(e)}`;
      break;
    }
  }
  batchNote.value = `本批生成${completed}条，跳过有效评价${skipped}条，剩余${serials.length - completed - skipped}条。${stoppedByError ? `已停止：${stoppedByError}；先刷新核对，不自动重试。` : stopBatch.value ? "已按要求停止。" : "本批结束。"}`;
  batchRunning.value = false;
  await load();
}
const labels: Record<string, string> = {
  APPROVED: "已通过",
  REJECTED: "已拒绝",
  CANCELED: "已撤回",
  PENDING: "审批中",
  DELETED: "已删除",
  recommend_approve: "建议同意",
  return_materials: "退补材料",
  human_review: "转人工评估"
};
const decision = computed(() =>
  detail.value?.review
    ? labels[detail.value.review.result.decision]
    : "尚未跨单评价"
);
function message(err: unknown) {
  const e = err as {
    response?: { data?: { detail?: string } };
    message?: string;
  };
  return e.response?.data?.detail || e.message || "读取失败，请重试";
}
function money(row: HistoryCase) {
  return (
    row.amounts.map(a => `${a.amount} ${a.currency}`).join("；") || "未提取金额"
  );
}
async function load() {
  loading.value = true;
  error.value = "";
  try {
    const [rows, risks] = await Promise.all([
      listHistory({
        page: page.value,
        q: q.value,
        workflow: workflow.value,
        scene: scene.value
      }),
      getHistorySignals()
    ]);
    data.value = rows;
    signals.value = risks.items;
  } catch (e) {
    error.value = message(e);
  } finally {
    loading.value = false;
  }
}
function search() {
  page.value = 1;
  load();
}
async function open(serial: string) {
  selected.value = serial;
  drawer.value = true;
  detail.value = null;
  detailError.value = "";
  detailLoading.value = true;
  question.value = "";
  try {
    const result = await getHistory(serial);
    if (selected.value === serial) {
      detail.value = result;
      contextNote.value = result.case.business_context?.note || "";
      evidence.value = Object.fromEntries(
        result.followups.map(t => [t.id, t.evidence])
      );
    }
  } catch (e) {
    if (selected.value === serial) detailError.value = message(e);
  } finally {
    if (selected.value === serial) detailLoading.value = false;
  }
}
async function evaluate() {
  const serial = selected.value;
  evaluating.value = true;
  try {
    await evaluateHistory(serial);
    await open(serial);
    await load();
  } catch (e) {
    detailError.value = message(e);
  } finally {
    evaluating.value = false;
  }
}
async function importFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0];
  if (!file) return;
  importing.value = true;
  try {
    if (file.size > 5 * 1024 * 1024) throw new Error("导入文件应小于5MB");
    const result = await importHistory(JSON.parse(await file.text()));
    ElMessage.success(`已核对${result.count}条，新增或更新${result.changed}条`);
    await load();
  } catch (e) {
    error.value = message(e);
  } finally {
    importing.value = false;
    if (fileInput.value) fileInput.value.value = "";
  }
}
async function followup() {
  if (!owner.value || question.value.trim().length < 5) return;
  saving.value = true;
  try {
    await createHistoryFollowup(selected.value, {
      owner_id: owner.value,
      question: question.value
    });
    await open(selected.value);
    await load();
  } catch (e) {
    detailError.value = message(e);
  } finally {
    saving.value = false;
  }
}
async function saveContext() {
  if (!detail.value) return;
  saving.value = true;
  try {
    await saveHistoryContext(selected.value, {
      expected_hash: detail.value.edit_hash,
      note: contextNote.value
    });
    await open(selected.value);
  } catch (e) {
    detailError.value = message(e);
  } finally {
    saving.value = false;
  }
}
async function resolve(task: Followup) {
  saving.value = true;
  try {
    await resolveHistoryFollowup(task.id, {
      version: task.version,
      status: "resolved",
      evidence: evidence.value[task.id]
    });
    await open(selected.value);
    await load();
  } catch (e) {
    detailError.value = message(e);
  } finally {
    saving.value = false;
  }
}
onMounted(async () => {
  await load();
  try {
    owners.value = (await getHistoryOwners()).items;
  } catch (e) {
    error.value = message(e);
  }
});
</script>

<template>
  <main class="ai-history">
    <PageHeader
      title="审批AI员工"
      subtitle="将本单、历史与后续结果放在一起判断"
    >
      <el-button
        class="studio-primary"
        :disabled="!batchSelection.length || evaluating"
        :loading="batchRunning"
        @click="evaluateBatch"
        >批量跨单评价（{{ batchSelection.length }}）</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="batchRunning"
        :loading="importing"
        @click="fileInput?.click()"
        >导入脱敏历史</el-button
      >
      <input
        ref="fileInput"
        class="file-input"
        type="file"
        accept="application/json,.json"
        aria-label="导入脱敏审批JSON"
        @change="importFile"
      />
    </PageHeader>
    <NoticeBar
      title="当前为影子预审与历史工作台"
      description="只记录AI建议和跟进证据；未启用正式审批、付款或自动评论。历史通过不代表AI评测通过。"
    />
    <NoticeBar v-if="batchNote" :title="batchNote"
      ><template v-if="batchRunning" #actions
        ><el-button @click="stopBatch = true"
          >完成当前项后停止</el-button
        ></template
      ></NoticeBar
    >
    <MetricGrid>
      <MetricCard
        label="筛选内审批"
        :value="data.total"
        caption="只统计已导入记录"
      />
      <MetricCard
        label="跨单评价版本"
        :value="data.reviews"
        caption="全部已保存版本，不是通过数量"
      />
      <MetricCard
        label="未完成跟进"
        :value="data.open_followups"
        caption="全部历史中的跟进记录"
      />
    </MetricGrid>
    <NoticeBar v-if="error" tone="danger" :title="error"
      ><template #actions
        ><el-button @click="load">重试</el-button></template
      ></NoticeBar
    >
    <SectionCard
      title="跨单关注事项"
      subtitle="全部导入数据中的候选线索；按快照截止前90天统计，不随下方台账筛选变化"
      flush
    >
      <el-table :data="signals" class="studio-table">
        <el-table-column label="关联对象" min-width="160"
          ><template #default="{ row }"
            >{{ row.kind }} · {{ row.object }}</template
          ></el-table-column
        >
        <el-table-column label="检测申请次数" prop="count" width="130" />
        <el-table-column label="建议负责人评估" prop="action" min-width="310" />
        <el-table-column label="依据与范围" min-width="260"
          ><template #default="{ row }"
            >{{ row.rule_status }}
            <div class="muted">
              截止 {{ row.through.slice(0, 10) }}；{{ row.serials.join("、") }}
            </div>
            <el-button link @click="open(row.latest)"
              >查看关联审批</el-button
            ></template
          ></el-table-column
        >
        <template #empty
          ><EmptyState
            title="当前没有重复检测线索"
            description="仅检查已导入记录；不能解释为全部产品合规。"
        /></template>
      </el-table>
    </SectionCard>
    <SectionCard
      title="审批台账"
      subtitle="按提交人、店铺或事由查询；打开单据查看此前90天关联历史"
      flush
    >
      <div class="filters">
        <el-input
          v-model="q"
          clearable
          aria-label="搜索审批"
          placeholder="编号、提交人、店铺、事由"
          @keyup.enter="search"
        />
        <el-select
          v-model="workflow"
          clearable
          aria-label="审批流程"
          placeholder="全部流程"
          @change="search"
          ><el-option label="付款申请" value="payment" /><el-option
            label="信用卡额度申请"
            value="credit"
        /></el-select>
        <el-select
          v-model="scene"
          clearable
          aria-label="业务场景"
          placeholder="全部场景"
          @change="search"
          ><el-option v-for="s in data.scenes" :key="s" :value="s" :label="s"
        /></el-select>
        <el-button @click="search">查询</el-button>
      </div>
      <el-table
        v-loading="loading"
        :data="data.items"
        class="studio-table"
        @selection-change="
          (rows: HistoryCase[]) => (batchSelection = rows.map(r => r.serial))
        "
      >
        <el-table-column
          type="selection"
          width="48"
          :selectable="() => !batchRunning"
        />
        <el-table-column label="审批编号" prop="serial" min-width="145"
          ><template #default="{ row }"
            ><el-button link @click="open(row.serial)">{{
              row.serial
            }}</el-button></template
          ></el-table-column
        >
        <el-table-column label="场景／店铺" min-width="210"
          ><template #default="{ row }"
            >{{ row.scene }}
            <div class="muted">
              {{ row.stores.join("、") || "未提取店铺" }}
            </div></template
          ></el-table-column
        >
        <el-table-column label="提交人" min-width="110"
          ><template #default="{ row }">{{
            row.applicant || "未匹配姓名"
          }}</template></el-table-column
        >
        <el-table-column label="原审批状态" min-width="110"
          ><template #default="{ row }">{{
            labels[row.status] || row.status
          }}</template></el-table-column
        >
        <el-table-column label="原表单金额" min-width="150"
          ><template #default="{ row }"
            >{{ money(row) }}
            <div v-if="row.workflow === 'credit'" class="muted">
              实际统一美元，执行额另看节点证据
            </div></template
          ></el-table-column
        >
        <el-table-column label="提交时间" min-width="180"
          ><template #default="{ row }">{{
            row.submitted_at.slice(0, 19).replace("T", " ")
          }}</template></el-table-column
        >
        <template #empty
          ><EmptyState
            title="暂无已导入审批"
            description="导入经过脱敏的历史记录后查看。"
        /></template>
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :page-size="30"
        :total="data.total"
        layout="prev, pager, next, total"
        @current-change="load"
      />
    </SectionCard>
    <el-drawer
      v-model="drawer"
      class="studio-drawer"
      title="审批历史与AI判断"
      size="min(960px, 96vw)"
      append-to-body
    >
      <div v-loading="detailLoading" class="detail">
        <NoticeBar v-if="detailError" tone="danger" :title="detailError" />
        <template v-if="detail">
          <SectionCard
            :title="`${detail.case.serial} · ${detail.case.scene}`"
            variant="plain"
          >
            <p>
              提交人：{{ detail.case.applicant || "未匹配姓名" }}　{{
                detail.case.workflow === "credit"
                  ? "实际审批人"
                  : "已匹配历史处理人（含办理节点）"
              }}：{{ detail.case.approvers.join("、") || "未提取" }}
            </p>
            <p>
              店铺：{{
                detail.case.stores.join("、") || "未提取"
              }}　原表单金额：{{ money(detail.case) }}
            </p>
            <p v-if="detail.case.workflow === 'credit'" class="muted">
              信用卡业务实际统一美元。此处保留原表单，GBP原值不能直接改成同数值USD；执行美元金额见节点或截图证据。
            </p>
            <p class="pre">{{ detail.case.facts }}</p>
            <p class="muted">{{ detail.case.source_note }}</p>
            <details v-if="detail.case.published_comment">
              <summary>已发布AI评论</summary>
              <p class="pre">{{ detail.case.published_comment }}</p>
            </details>
          </SectionCard>
          <SectionCard :title="decision" variant="plain">
            <NoticeBar
              v-if="detail.review && !detail.review.current"
              title="资料已变化，旧评价需重评"
            />
            <template v-if="detail.review">
              <p>{{ detail.review.result.summary }}</p>
              <div
                v-for="(finding, i) in detail.review.result.findings"
                :key="i"
                class="finding"
              >
                <strong>{{ finding.title }}</strong>
                <p>{{ finding.basis }}</p>
                <p>
                  依据：<el-button
                    v-for="serial in finding.source_serials"
                    :key="serial"
                    link
                    @click="open(serial)"
                    >{{ serial }}</el-button
                  >
                </p>
                <p>{{ finding.owner_role }}：{{ finding.action }}</p>
                <el-button
                  :disabled="evaluating"
                  @click="question = finding.action"
                  >带入负责人跟进</el-button
                >
              </div>
              <p v-if="detail.review.result.missing_context.length">
                下一步补充：{{
                  detail.review.result.missing_context.join("；")
                }}
              </p>
              <p class="muted">
                {{ detail.review.model }} · {{ detail.review.created_at }} ·
                已保存{{ detail.review_history.length }}个版本
              </p>
              <details>
                <summary>历次评价记录</summary>
                <p v-for="r in detail.review_history" :key="r.id">
                  {{ r.created_at }} · {{ labels[r.result.decision] }} ·
                  {{ r.result.summary }}
                </p>
              </details>
            </template>
            <el-button
              class="studio-primary"
              :disabled="batchRunning"
              :loading="evaluating"
              @click="evaluate"
              >{{
                evaluating ? "DeepSeek正在结合历史评估" : "用DeepSeek跨单评价"
              }}</el-button
            >
            <p class="muted">
              规则尚待Owner验收；建议同意也不会触发正式审批。评价只发送脱敏摘要。
            </p>
          </SectionCard>
          <SectionCard
            title="补充业务上下文"
            subtitle="保留原始申请；补充产品对应、检测结果或退款证据后重新评价"
            variant="plain"
          >
            <el-input
              v-model="contextNote"
              type="textarea"
              :rows="4"
              maxlength="5000"
              aria-label="业务上下文"
              placeholder="写清事实、证据来源和确认人；不要填密码、完整卡号、收款码或API密钥"
            />
            <el-button
              :loading="saving"
              :disabled="!contextNote.trim()"
              @click="saveContext"
              >保存上下文</el-button
            >
            <p class="muted">
              记录操作者及时间；补充内容不会替代Owner阶段确认。资料变化后旧评价失效。
            </p>
          </SectionCard>
          <SectionCard
            :title="`关联历史 · ${detail.history.length}条`"
            :subtitle="detail.coverage"
            variant="plain"
            flush
          >
            <el-table :data="detail.history" class="studio-table">
              <el-table-column label="审批编号" min-width="145"
                ><template #default="{ row }"
                  ><el-button
                    :disabled="evaluating"
                    link
                    @click="open(row.serial)"
                    >{{ row.serial }}</el-button
                  ></template
                ></el-table-column
              >
              <el-table-column label="关联依据" min-width="130"
                ><template #default="{ row }">{{
                  row.relations.join("、")
                }}</template></el-table-column
              >
              <el-table-column label="场景" prop="scene" min-width="150" />
              <el-table-column label="金额／状态" min-width="150"
                ><template #default="{ row }"
                  >{{ money(row) }}
                  <div>{{ labels[row.status] }}</div></template
                ></el-table-column
              >
            </el-table>
          </SectionCard>
          <SectionCard
            title="负责人跟进"
            subtitle="门户登记，不发送消息；登记结果不代替Owner本人签认"
            variant="plain"
          >
            <div
              v-for="task in detail.followups"
              :key="task.id"
              class="finding"
            >
              <strong
                >{{ task.owner_name }} ·
                {{
                  task.status === "resolved" ? "已登记处理证据" : "未完成"
                }}</strong
              >
              <p>{{ task.question }}</p>
              <el-input
                v-model="evidence[task.id]"
                type="textarea"
                :rows="2"
                aria-label="处理证据"
                placeholder="处理结论及证据位置，至少5字"
              />
              <el-button
                :disabled="
                  saving || (evidence[task.id] || '').trim().length < 5
                "
                @click="resolve(task)"
                >登记处理结果</el-button
              >
              <p class="muted">最后登记账号ID：{{ task.updated_by }}</p>
            </div>
            <el-select
              v-model="owner"
              aria-label="跟进Owner"
              placeholder="选择负责人"
              ><el-option
                v-for="p in owners"
                :key="p.id"
                :label="p.name"
                :value="p.id"
            /></el-select>
            <el-input
              v-model="question"
              type="textarea"
              :rows="3"
              aria-label="跟进事项"
              placeholder="请负责人评估的具体问题与需要回填的结果"
            />
            <el-button
              :loading="saving"
              :disabled="!owner || question.trim().length < 5"
              @click="followup"
              >记录跟进事项</el-button
            >
          </SectionCard>
        </template>
      </div>
    </el-drawer>
  </main>
</template>

<style scoped>
.ai-history,
.detail {
  display: grid;
  gap: 16px;
  color: var(--ink-body);
  font-size: var(--text-base);
}
.file-input {
  display: none;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 16px;
}
.filters .el-input {
  flex: 2;
  min-width: 200px;
}
.filters .el-select {
  flex: 1;
  min-width: 160px;
}
.muted {
  color: var(--ink-muted);
  font-size: var(--text-reading);
}
.pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.finding {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}
.detail p {
  margin: 12px 0;
  line-height: 1.7;
}
.detail .el-textarea,
.detail .el-select {
  margin: 12px 0;
}
.el-pagination {
  padding: 16px;
  flex-wrap: wrap;
}
:deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
</style>
