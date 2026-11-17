<script setup lang="ts">
import "./clearance-ui.scss";
import {
  computed,
  ref,
  watch,
  onMounted,
  onActivated,
  onDeactivated,
  onUnmounted
} from "vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import { http } from "@/utils/http";
import PlanChoice from "./PlanChoice.vue";
import ProductIdentity from "./ProductIdentity.vue";
import PurchasePlans from "./PurchasePlans.vue";
import { isDisposalPlan, readPlanChoice } from "./plan-choice";
import { clearanceError } from "@/api/procurement-clearance";
const props = withDefaults(
  defineProps<{
    owner: number | "";
    query: string;
    mode?: "aged120" | "near120";
  }>(),
  { mode: "aged120" }
);
const emit = defineEmits<{
  owners: [value: { id: number; name: string; groups?: string[] }[]];
  scope: [value: { kind: "self" | "team" | "all"; label: string }];
  saved: [];
}>();
interface RiskRow {
  imageUrl?: string;
  workState?: string;
  id: string;
  version: number;
  plan: { text?: string; deadline?: string; updatedAt?: string };
  canEdit: boolean;
  totalStock: number;
  sku: string;
  name: string;
  warehouse: string;
  group: string;
  owner: string;
  ownerBasis: string;
  planSn?: string;
  planWarehouse?: string;
  planMatch?: string;
  planCreatedAt?: string;
  planQueriedAt?: string;
  stock: number;
  near120: number;
  aged120: number;
  nearMonthly: string;
  agedMonthly: string;
  rate: string;
  isChild: boolean;
  agedRatio: string | null;
}
interface RiskData {
  ownerScope?: { kind: "self" | "team" | "all"; label: string };
  planCounts?: {
    all: number;
    filled: number;
    unfilled: number;
    exceptions: number;
  };
  ready: boolean;
  warning: string;
  queriedAt: string;
  sourceNote?: string;
  summary: Record<string, number | string>;
  owners: { id: number; name: string; groups?: string[] }[];
  total: number;
  items: RiskRow[];
  basis?: string;
}
const data = ref<RiskData>();
const busy = ref(false);
const error = ref("");
const kind = computed(() => props.mode);
const aged = computed(() => props.mode === "aged120");
const page = ref(1);
const initialPlanState =
  typeof window === "undefined"
    ? ""
    : new URLSearchParams(window.location.hash.split("?")[1] || "").get(
        "plan_state"
      ) || "";
const planState = ref(
  ["filled", "unfilled", "exceptions"].includes(initialPlanState)
    ? initialPlanState
    : ""
);
let draftSequence = 0;
interface PlanDraft {
  key: number;
  version: number;
  text: string;
  deadline: string;
  originalText: string;
  originalDeadline: string;
  saving: boolean;
  error: string;
  notice: string;
}
const drafts = ref<Record<string, PlanDraft>>({});
function newDraft(row: RiskRow): PlanDraft {
  return {
    key: ++draftSequence,
    version: row.version,
    text: row.plan.text || "",
    deadline: row.plan.deadline || "",
    originalText: row.plan.text || "",
    originalDeadline: row.plan.deadline || "",
    saving: false,
    error: "",
    notice: ""
  };
}
function dirty(draft: PlanDraft) {
  return (
    draft.text !== draft.originalText ||
    draft.deadline !== draft.originalDeadline
  );
}
const editing = computed(() =>
  Object.values(drafts.value).some(d => dirty(d) || d.saving)
);
function reset(row: RiskRow) {
  drafts.value[row.id] = newDraft(row);
}
async function save(row: RiskRow) {
  const draft = drafts.value[row.id];
  if (
    !aged.value ||
    !row.canEdit ||
    row.aged120 <= 0 ||
    draft.saving ||
    !dirty(draft)
  )
    return;
  draft.saving = true;
  draft.error = "";
  draft.notice = "";
  try {
    const saved = await http.request<{
      version: number;
      plan: RiskRow["plan"];
      batchSync?: { blockedBatches: string[] };
    }>("put", `/api/procurement-clearance/daily-inventory/${row.id}/plan`, {
      data: {
        version: draft.version,
        text: draft.text,
        deadline: isDisposalPlan(draft.text) ? "" : draft.deadline || ""
      }
    });
    row.version = saved.version;
    row.plan = saved.plan;
    Object.assign(draft, newDraft(row), {
      notice: saved.batchSync?.blockedBatches.length
        ? `已保存；${saved.batchSync.blockedBatches.length}个已发起审批批次保持原版本`
        : "已保存，共同负责人共享此方案"
    });
    emit("saved");
    await load();
  } catch (e) {
    draft.error = clearanceError(e);
  } finally {
    draft.saving = false;
  }
}
let revision = 0;
let panelActive = true;
let backgroundRefreshing = false;
async function load(reset = false, background = false) {
  if (
    background &&
    (!panelActive ||
      document.visibilityState === "hidden" ||
      editing.value ||
      busy.value ||
      backgroundRefreshing)
  )
    return;
  if (background) backgroundRefreshing = true;
  if (reset) page.value = 1;
  const current = ++revision;
  if (!background) {
    busy.value = true;
    error.value = "";
  }
  try {
    const result = await http.request<RiskData>(
      "get",
      "/api/procurement-clearance/daily-inventory",
      {
        timeout: 60000,
        params: {
          owner_id: props.owner || undefined,
          q: props.query,
          kind: kind.value,
          page: page.value,
          plan_state: aged.value ? planState.value : ""
        }
      }
    );
    if (
      panelActive &&
      current === revision &&
      (!background || !editing.value)
    ) {
      for (const row of result.items) {
        const draft = drafts.value[row.id];
        if (
          !draft ||
          (!dirty(draft) &&
            !draft.saving &&
            (draft.version !== row.version ||
              draft.originalText !== (row.plan.text || "") ||
              draft.originalDeadline !== (row.plan.deadline || "")))
        ) {
          drafts.value[row.id] = {
            ...newDraft(row),
            notice: draft?.notice || ""
          };
        }
      }
      if (JSON.stringify(data.value) !== JSON.stringify(result))
        data.value = result;
      emit("owners", result.owners);
      if (result.ownerScope) emit("scope", result.ownerScope);
    }
  } catch (e) {
    if (panelActive && current === revision) {
      if (!background) data.value = undefined;
      error.value = clearanceError(e);
    }
  } finally {
    if (background) backgroundRefreshing = false;
    else if (current === revision) busy.value = false;
  }
}
watch(
  () => [props.owner, props.query, props.mode],
  () => load(true)
);
let poll: ReturnType<typeof setInterval> | undefined;
onMounted(() => {
  void load();
  poll = setInterval(() => {
    void load(false, true);
  }, 30000);
});
onActivated(() => {
  panelActive = true;
  void load(false, true);
});
onDeactivated(() => {
  panelActive = false;
  ++revision;
  busy.value = false;
});
onUnmounted(() => {
  panelActive = false;
  if (poll) clearInterval(poll);
  ++revision;
});
defineExpose({ refresh: () => load() });
</script>
<template>
  <section class="inventory-risks" aria-label="库存风险提醒">
    <h3>{{ aged ? "超120天库存 · 方案处理" : "临近120天告警（只读）" }}</h3>
    <p class="risk-note">
      {{
        aged
          ? "每日库存中的全部超120天商品（当前可见范围），不依赖采购批次。填写方案后由采购统一汇总审批；临期商品在临期告警区查看。"
          : "仅提醒91–119天库存风险，不在此填写清仓方案。请提前核对销售、发货安排和实物状态。"
      }}
    </p>
    <p v-if="aged" class="risk-note">
      逐行填写并保存；计划日期用于费用预测。保存同步未发起审批批次，已发起审批版本保留。切换筛选或翻页时，本页未保存修改暂存，离开页面前请保存。
    </p>
    <el-alert
      v-if="error || data?.warning"
      :title="error || data?.warning || ''"
      type="warning"
      :closable="false"
    />
    <template v-if="data?.ready">
      <div
        v-if="aged"
        class="inline-plan-actions"
        role="group"
        aria-label="方案填写情况"
      >
        <el-button
          v-for="option in [
            { value: '', label: '全部', count: data.planCounts?.all },
            {
              value: 'filled',
              label: '已填写',
              count: data.planCounts?.filled
            },
            {
              value: 'unfilled',
              label: '未填写',
              count: data.planCounts?.unfilled
            },
            {
              value: 'exceptions',
              label: '异常',
              count: data.planCounts?.exceptions
            }
          ]"
          :key="option.value"
          :class="
            planState === option.value ? 'studio-primary' : 'studio-ghost'
          "
          :aria-pressed="planState === option.value"
          :disabled="busy"
          @click="
            planState = option.value;
            load(true);
          "
          >{{ option.label }}（{{ option.count ?? "—" }}）</el-button
        >
      </div>
      <MetricGrid plain>
        <MetricCard
          :label="aged ? '超120天商品' : '临近120天商品'"
          :value="data.summary[aged ? 'agedProducts' : 'nearProducts'] ?? 0"
        />
        <MetricCard
          :label="aged ? '超120天库存数量' : '91–119天库存数量'"
          :value="data.summary[aged ? 'agedQuantity' : 'nearQuantity'] ?? 0"
        />
        <MetricCard
          :label="aged ? '超120天月费估算（元）' : '跨线后新增月费估算（元）'"
          :value="data.summary[aged ? 'agedMonthly' : 'nearMonthly'] ?? '0.00'"
        />
      </MetricGrid>
      <p class="risk-note">
        {{ data.sourceNote || "完整库存快照" }}：{{
          data.queriedAt
            ? new Date(data.queriedAt).toLocaleString("zh-CN", {
                hour12: false
              })
            : "未知"
        }}
        · {{ data.basis }}
      </p>
      <el-table
        v-loading="busy"
        :data="data.items"
        class="clearance-data-table studio-table"
        row-key="id"
        :inert="busy || undefined"
        :empty-text="
          aged ? '当前条件下暂无超120天库存' : '当前条件下暂无临期库存告警'
        "
      >
        <el-table-column label="商品" min-width="225"
          ><template #default="{ row }"
            ><ProductIdentity
              :sku="row.sku"
              :name="row.name"
              :image-url="row.imageUrl"
            />
            <PurchasePlans
              :context="{ identity: row.id }"
              :label="`查看${row.sku}采购计划`"
            />
            <el-tag v-if="row.workState" type="warning">{{
              row.workState === "new" ? "新进入超120天" : "填写后数量变化"
            }}</el-tag>
            <span class="risk-note">{{ row.isChild ? "子体" : "成品" }}</span>
            <div v-if="row.planMatch === 'cross_warehouse'" class="risk-note">
              <el-tooltip
                :content="`采购计划创建：${row.planCreatedAt || '未登记'}；计划取数：${row.planQueriedAt || '未登记'}`"
              >
                <span
                  >跨仓补充：{{ row.planWarehouse }} · {{ row.planSn }}</span
                >
              </el-tooltip>
            </div>
          </template></el-table-column
        >
        <el-table-column label="负责人 / 组别" min-width="170">
          <template #default="{ row }">
            <div>{{ row.owner }}</div>
            <div class="risk-note">{{ row.group || "组别待核对" }}</div>
            <div v-if="row.owner.includes('、')" class="risk-note">
              共同处理 · 共享一份方案
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="warehouse" label="仓库" min-width="105" />
        <el-table-column label="在仓 / 总库存" width="95" align="right">
          <template #default="{ row }"
            >{{ row.stock }} / {{ row.totalStock }}</template
          >
        </el-table-column>
        <el-table-column
          :label="aged ? '超120天库存' : '91–119天库存'"
          width="100"
          align="right"
          ><template #default="{ row }">{{
            aged ? row.aged120 : row.near120
          }}</template></el-table-column
        >
        <el-table-column
          :label="aged ? '超120天月费估算' : '跨线新增月费估算'"
          width="135"
          align="right"
          ><template #default="{ row }"
            >¥{{ aged ? row.agedMonthly : row.nearMonthly }}
            <div class="risk-note">{{ row.rate }}元/个/月</div></template
          ></el-table-column
        >
        <el-table-column label="库存提醒" width="80">
          <template #default="{ row }">
            <el-tooltip
              placement="top"
              :content="`${row.near120}个临近120天，跨线新增约${row.nearMonthly}元/月；超120天${row.aged120}个，占在仓${row.agedRatio ?? '待核对'}%。先核对销售、发货和实物状态。负责人依据：${row.ownerBasis || '门户部门负责人'}`"
            >
              <el-tag :type="aged ? 'danger' : 'warning'">{{
                aged ? "已超期" : "临期告警"
              }}</el-tag>
            </el-tooltip>
          </template>
        </el-table-column>
        <el-table-column v-if="aged" label="填写运营方案" min-width="320">
          <template #default="{ row }">
            <div v-if="row.canEdit && drafts[row.id]" class="inline-plan">
              <PlanChoice
                :key="drafts[row.id].key"
                v-model="drafts[row.id].text"
                :saved-value="drafts[row.id].originalText"
                :disabled="drafts[row.id].saving"
                :label="`${row.sku} 处理方案`"
                :product-context="{ identity: row.id }"
                @transferred="
                  delete drafts[row.id];
                  load();
                "
              />
              <el-date-picker
                v-if="readPlanChoice(drafts[row.id].text).kind === 'legacy'"
                v-model="drafts[row.id].deadline"
                type="date"
                value-format="YYYY-MM-DD"
                placeholder="计划截止日期（选填）"
                :aria-label="`${row.sku} 计划截止日期，用于费用预测`"
                :disabled="drafts[row.id].saving"
              />
              <div class="inline-plan-actions">
                <el-button
                  v-if="dirty(drafts[row.id])"
                  class="studio-primary"
                  :loading="drafts[row.id].saving"
                  :disabled="!dirty(drafts[row.id])"
                  @click="save(row)"
                  >保存方案</el-button
                >
                <el-button
                  v-if="dirty(drafts[row.id])"
                  class="studio-ghost"
                  :disabled="drafts[row.id].saving"
                  @click="reset(row)"
                  >撤销修改</el-button
                >
                <span class="risk-note" role="status">{{
                  dirty(drafts[row.id]) ? "未保存" : drafts[row.id].notice
                }}</span>
              </div>
              <p
                v-if="drafts[row.id].error"
                class="inline-plan-error"
                role="alert"
              >
                {{ drafts[row.id].error }}
              </p>
            </div>
            <template v-else>
              <div>{{ row.plan.text || "空白（默认延长）" }}</div>
              <div v-if="row.plan.deadline" class="risk-note">
                计划截止：{{ row.plan.deadline }}
              </div>
              <span class="risk-note">只读</span>
            </template>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :total="data.total"
        :page-size="10"
        layout="total, prev, pager, next"
        :disabled="busy"
        @current-change="load()"
      />
    </template>
    <el-empty
      v-else-if="!busy && !error"
      description="暂无可用完整快照，不能据超120天审批明细推算临界库存。"
    />
  </section>
</template>
<style scoped>
.inventory-risks {
  min-width: 0;
  margin: 16px 0;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--line);
}
.inventory-risks h3 {
  font-size: var(--text-reading);
  font-weight: 600;
}
.risk-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
.inline-plan {
  display: grid;
  gap: 10px;
  padding-block: 6px;
}
.inline-plan :deep(.el-date-editor) {
  width: 100%;
}
.inline-plan-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.inline-plan-actions .el-button + .el-button {
  margin-left: 0;
}
.inline-plan-error {
  color: var(--danger-ink);
  font-size: var(--text-reading);
  margin: 0;
}
</style>
