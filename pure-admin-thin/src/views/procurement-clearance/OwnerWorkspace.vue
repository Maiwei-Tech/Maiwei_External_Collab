<script setup lang="ts">
import "./clearance-ui.scss";
import { computed, onMounted, ref, watch } from "vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import MetricGrid from "@/components/portal/MetricGrid.vue";
import MetricCard from "@/components/portal/MetricCard.vue";
import PlanChoice from "./PlanChoice.vue";
import PurchasePlans from "./PurchasePlans.vue";
import { http } from "@/utils/http";
import OwnerInventoryRisks from "./OwnerInventoryRisks.vue";
import {
  savePlanTask,
  clearanceOwnerWorkspace,
  clearanceOwnerTask,
  clearanceError,
  type OwnerWorkspaceData,
  type OwnerWorkspaceTask,
  type PlanDetail
} from "@/api/procurement-clearance";
const props = defineProps<{ mode: "daily" | "tasks" }>();
const data = ref<OwnerWorkspaceData>();
const owner = ref<number | "">("");
const state = ref("");
const section = ref("daily");
const q = ref("");
const appliedQ = ref("");
const riskOwners = ref<{ id: number; name: string; groups?: string[] }[]>([]);
const nearOwners = ref<{ id: number; name: string; groups?: string[] }[]>([]);
const dailyScope = ref<{ kind: "self" | "team" | "all"; label: string }>();
const currentScope = computed(() =>
  props.mode === "tasks" ? data.value?.ownerScope : dailyScope.value
);
const ownerLabel = computed(() => currentScope.value?.label || "当前权限范围");
const riskPanel = ref<InstanceType<typeof OwnerInventoryRisks>>();
const nearPanel = ref<InstanceType<typeof OwnerInventoryRisks>>();
const ownerOptions = computed(() =>
  Array.from(
    new Map(
      (props.mode === "tasks"
        ? data.value?.owners || []
        : section.value === "near"
          ? nearOwners.value
          : riskOwners.value
      ).map(p => [p.id, p])
    ).values()
  ).sort((a, b) => a.name.localeCompare(b.name, "zh-CN"))
);
watch(section, () => {
  owner.value = "";
});
const page = ref(1);
const busy = ref(false);
const error = ref("");
const drawer = ref(false);
const detailBusy = ref(false);
const detail = ref<PlanDetail & { canEdit?: boolean; canSubmit?: boolean }>();
const rowSaving = ref(false);
const rowError = ref("");
const detailPage = ref(1);
const kinds = [
  { key: "", label: "全部任务", icon: "ri/file-list-3-line", field: "total" },
  {
    key: "pending",
    label: "待填写 / 提交",
    icon: "ri/file-list-3-line",
    field: "pending"
  },
  {
    key: "feedback",
    label: "待采购处理反馈",
    icon: "ri/error-warning-line",
    field: "feedback"
  },
  {
    key: "submitted",
    label: "已提交",
    icon: "ri/checkbox-circle-line",
    field: "submitted"
  },
  {
    key: "finalized",
    label: "已生成文件",
    icon: "ri/shield-check-line",
    field: "finalized"
  }
];
const labels: Record<string, string> = {
  multi: "多平台",
  australia: "澳洲",
  amazon: "亚马逊",
  distribution: "铺货"
};
const shownRows = computed(() =>
  (detail.value?.rows || []).slice(
    (detailPage.value - 1) * 20,
    detailPage.value * 20
  )
);
let revision = 0;
async function load(reset = false) {
  appliedQ.value = q.value;
  if (props.mode !== "tasks") return;
  if (reset) page.value = 1;
  const current = ++revision;
  busy.value = true;
  error.value = "";
  try {
    const result = await clearanceOwnerWorkspace({
      owner_id: owner.value || undefined,
      state: state.value,
      q: q.value,
      page: page.value
    });
    if (current === revision) data.value = result;
  } catch (e) {
    if (current === revision) {
      data.value = undefined;
      error.value = clearanceError(e);
    }
  } finally {
    if (current === revision) busy.value = false;
  }
}
function acceptDetail(
  value: PlanDetail & { canEdit?: boolean; canSubmit?: boolean }
) {
  value.rows.forEach(row => {
    row.savedPlan = row.运营方案;
  });
  detail.value = value;
}
async function open(row: OwnerWorkspaceTask) {
  rowError.value = "";
  drawer.value = true;
  detailBusy.value = true;
  detail.value = undefined;
  detailPage.value = 1;
  try {
    acceptDetail(await clearanceOwnerTask(row.id));
  } catch (e) {
    error.value = clearanceError(e);
    drawer.value = false;
  } finally {
    detailBusy.value = false;
  }
}
async function saveRow(row: PlanDetail["rows"][number]) {
  if (!detail.value) return;
  rowSaving.value = true;
  rowError.value = "";
  const pending = Object.fromEntries(
    detail.value.rows
      .filter(r => r.rowId !== row.rowId && r.运营方案 !== r.savedPlan)
      .map(r => [r.rowId, r.运营方案])
  );
  try {
    const result = await http.request<PlanDetail & { canEdit: boolean }>(
      "put",
      `/api/procurement-clearance/owner-workspace/${detail.value.id}/plan`,
      {
        data: {
          version: detail.value.version,
          rowId: row.rowId,
          planVersion: Number(row.dailyVersion || 0),
          text: row.运营方案,
          deadline: row.extensionDeadline || ""
        }
      }
    );
    acceptDetail(result);
    detail.value?.rows.forEach(r => {
      if (r.rowId in pending) r.运营方案 = pending[r.rowId];
    });
    await load();
    await riskPanel.value?.refresh();
  } catch (e) {
    rowError.value = clearanceError(e);
  } finally {
    rowSaving.value = false;
  }
}
async function submitTask() {
  if (!detail.value) return;
  rowSaving.value = true;
  rowError.value = "";
  try {
    const taskId = detail.value.id;
    const changed = detail.value.rows
      .filter(row => row.运营方案 !== row.savedPlan)
      .map(row => ({ rowId: row.rowId, text: row.运营方案 }));
    for (const proposal of changed) {
      const latest = detail.value.rows.find(
        row => row.rowId === proposal.rowId
      )!;
      acceptDetail(
        await http.request<PlanDetail & { canEdit: boolean }>(
          "put",
          `/api/procurement-clearance/owner-workspace/${taskId}/plan`,
          {
            data: {
              version: detail.value.version,
              rowId: proposal.rowId,
              planVersion: Number(latest.dailyVersion || 0),
              text: proposal.text,
              deadline: latest.extensionDeadline || ""
            }
          }
        )
      );
    }
    await savePlanTask(taskId, detail.value.version, {}, true);
    acceptDetail(await clearanceOwnerTask(taskId));
    await load();
  } catch (e) {
    rowError.value = clearanceError(e);
  } finally {
    rowSaving.value = false;
  }
}
function select(key: string) {
  state.value = key;
  void load(true);
}
onMounted(() => load());
defineExpose({
  refresh: () =>
    Promise.all([
      load(),
      riskPanel.value?.refresh(),
      nearPanel.value?.refresh()
    ])
});
</script>
<template>
  <SectionCard
    :title="mode === 'tasks' ? '流程运营方案待办' : '每日库存与方案'"
    :subtitle="
      mode === 'tasks'
        ? '仅显示采购流程分配的运营任务；日常方案在每日库存与方案统一维护。'
        : '维护当前权限范围内的日常库存方案；采购统一汇总审批，已发起审批的版本保留。'
    "
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div class="owner-tools">
      <el-select
        v-model="owner"
        :clearable="currentScope?.kind !== 'self'"
        :disabled="currentScope?.kind === 'self'"
        filterable
        aria-label="清仓负责人"
        :placeholder="ownerLabel"
        @change="load(true)"
        ><el-option :label="ownerLabel" value="" /><el-option
          v-for="person in ownerOptions"
          :key="person.id"
          :label="`${person.name} · ${person.groups?.join('、') || '组别待核对'}`"
          :value="person.id"
      /></el-select>
      <el-input
        v-model="q"
        clearable
        aria-label="负责人任务搜索"
        :placeholder="
          mode === 'tasks' ? 'SKU、品名、批次或组别' : 'SKU、品名或组别'
        "
        @keyup.enter="load(true)"
        @clear="load(true)"
      />
      <el-button class="studio-primary" :loading="busy" @click="load(true)"
        >查询</el-button
      >
    </div>
    <SegmentedControl
      v-if="mode === 'daily'"
      v-model="section"
      aria-label="工作台分区"
      :options="[
        { value: 'daily', label: '超120天库存 · 填写方案' },
        { value: 'near', label: '临期告警' }
      ]"
    />
    <OwnerInventoryRisks
      v-if="mode === 'daily'"
      v-show="section === 'daily'"
      ref="riskPanel"
      :owner="owner"
      :query="appliedQ"
      @owners="riskOwners = $event"
      @scope="dailyScope = $event"
    />
    <OwnerInventoryRisks
      v-if="mode === 'daily' && section === 'near'"
      ref="nearPanel"
      mode="near120"
      :owner="owner"
      :query="appliedQ"
      @owners="nearOwners = $event"
      @scope="dailyScope = $event"
    />
    <div v-if="mode === 'tasks'">
      <p class="owner-note">
        由采购发起的清仓批次产生；提交后由采购汇总审批。日常库存刷新不会新增或完成这些待办。
      </p>
      <MetricGrid
        ><MetricCard
          v-for="kind in kinds"
          :key="kind.key"
          :label="kind.label"
          :value="data?.summary[kind.field] ?? '—'"
          clickable
          :active="state === kind.key"
          @click="select(kind.key)"
      /></MetricGrid>
      <p class="owner-note">
        {{ data?.summary.products ?? 0 }} 条分配明细 ·
        {{ data?.summary.waitingRows ?? 0 }} 条未提交任务的空白方案 ·
        超120天库存
        {{ data?.summary.aged120 ?? "待核对" }}；共同填写明细已去重。
      </p>
      <el-table
        v-loading="busy"
        :data="data?.items || []"
        class="clearance-data-table studio-table"
        empty-text="当前条件下没有流程任务；日常库存请进入每日库存与方案"
      >
        <el-table-column label="负责人 / 分配范围" min-width="190"
          ><template #default="{ row }"
            ><strong>{{ row.name }}</strong>
            <div class="owner-note">
              {{ row.groups?.join("、") || "组别待核对" }} ·
              {{ labels[row.file] }}
              <div>分配范围：{{ row.group }}</div>
            </div></template
          ></el-table-column
        >
        <el-table-column label="处理批次" min-width="210"
          ><template #default="{ row }"
            >{{ row.batchName }}
            <div class="owner-note">
              {{ row.conversionId.slice(0, 8) }}
            </div></template
          ></el-table-column
        >
        <el-table-column label="填写进度" min-width="155"
          ><template #default="{ row }"
            ><el-progress
              :percentage="
                row.total ? Math.round((row.filled / row.total) * 100) : 0
              "
            /><span class="owner-note"
              >{{ row.filled }} / {{ row.total }} 条</span
            ></template
          ></el-table-column
        >
        <el-table-column label="状态 / 下一步" min-width="220"
          ><template #default="{ row }"
            ><div>
              <IconifyIconOffline
                :icon="
                  kinds.find(k => k.key === row.category)?.icon ||
                  'ri/file-list-3-line'
                "
              />
              {{ kinds.find(k => k.key === row.category)?.label }}
            </div>
            <div class="owner-note">
              {{
                row.openFeedbackCount
                  ? `${row.openFeedbackCount}条反馈待采购处理，可继续保存其他方案`
                  : row.returnNote?.note ||
                    (row.category === "pending"
                      ? row.filled === row.total && row.total > 0
                        ? "方案已填齐，请提交采购"
                        : "填写处理方式，保存后提交采购；空白默认延长"
                      : row.category === "submitted"
                        ? "已交采购汇总，等待后续审批"
                        : row.canEdit
                          ? "可修改方案；保存后旧处置文件归档，采购需重新生成"
                          : "已发起审批，当前审批版本只读")
              }}
            </div></template
          ></el-table-column
        >
        <el-table-column label="操作" width="115" fixed="right"
          ><template #default="{ row }"
            ><el-button class="studio-primary" @click="open(row)">{{
              row.canEdit ? "填写方案" : "查看明细"
            }}</el-button></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :page-size="10"
        :total="data?.total || 0"
        layout="total, prev, pager, next"
        @current-change="load()"
      />
    </div>
    <el-drawer
      v-model="drawer"
      title="清仓待办 · 处理方案"
      size="80%"
      class="studio-drawer"
    >
      <div v-loading="detailBusy">
        <p class="owner-note">
          组别：{{ detail?.groups?.join("、") || "组别待核对" }}
        </p>
        <el-alert
          v-if="rowError"
          :title="rowError"
          type="error"
          :closable="false"
        />
        <p class="owner-note">
          {{
            detail?.canEdit
              ? "可直接修改。保存后同步日常方案及未发起审批的关联批次；已生成的处置文件将归档，需重新生成。"
              : "当前批次已发起审批或无处理权限，仅可查看审批版本。"
          }}
        </p>
        <el-table :data="shownRows" class="clearance-data-table studio-table"
          ><el-table-column label="SKU" width="180"
            ><template #default="{ row }"
              >{{ row.SKU
              }}<PurchasePlans
                v-if="detail"
                :context="{ taskId: detail.id, rowId: row.rowId }"
                :label="`查看${row.SKU}采购计划`" /></template></el-table-column
          ><el-table-column
            prop="品名"
            label="品名"
            min-width="200"
          /><el-table-column
            prop="仓库"
            label="仓库"
            min-width="150"
          /><el-table-column
            prop="120天以上库存"
            label="超120天库存"
            width="140"
          /><el-table-column prop="运营方案" label="处理方式" min-width="240"
            ><template #default="{ row }">
              <template v-if="detail?.canEdit">
                <PlanChoice
                  v-model="row.运营方案"
                  :saved-value="row.savedPlan"
                  :disabled="rowSaving"
                  :product-context="{ taskId: detail.id, rowId: row.rowId }"
                  @transferred="
                    drawer = false;
                    load();
                  "
                />
                <el-button
                  v-if="row.运营方案 !== row.savedPlan"
                  type="primary"
                  :loading="rowSaving"
                  @click="saveRow(row)"
                  >保存并同步批次</el-button
                >
              </template>
              <span v-else>{{ row["运营方案"] || "空白（默认延长）" }}</span>
            </template></el-table-column
          ></el-table
        ><el-pagination
          v-model:current-page="detailPage"
          :page-size="20"
          :total="detail?.rows.length || 0"
          layout="total, prev, pager, next"
        />
      </div>
      <template #footer>
        <el-button @click="drawer = false">关闭</el-button>
        <el-button
          v-if="detail?.canSubmit"
          type="primary"
          :loading="rowSaving"
          @click="submitTask"
          >填写完成，提交采购</el-button
        >
      </template>
    </el-drawer>
  </SectionCard>
</template>
<style scoped>
.owner-tools {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-bottom: 16px;
}
.owner-tools .el-select {
  width: 240px;
}
.owner-tools .el-input {
  width: 300px;
}
.owner-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.7;
}
</style>
