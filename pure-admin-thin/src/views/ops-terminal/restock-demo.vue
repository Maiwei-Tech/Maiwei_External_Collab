<script setup lang="ts">
/** Throwaway workflow prototype. Fixed sample data; memory only; no business API calls. */
import { computed, ref, watch } from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import SelectionBar from "@/components/portal/SelectionBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import RestockDemoContext from "./RestockDemoContext.vue";
import { createDemoTasks, type DemoTask } from "./restock-demo-data";

defineOptions({ name: "RestockWorkflowDemo" });
type View = "todo" | "verify" | "progress";
const tasks = ref(createDemoTasks());
const view = ref<View>("todo");
const actionFilter = ref("all");
const shop = ref("all");
const keyword = ref("");
const selected = ref<DemoTask[]>([]);
const table = ref();
const cartOpen = ref(false);
const followup = ref<DemoTask | null>(null);
const followupNote = ref("");
const nextReview = ref("2026-10-29");
const feedback = ref("");
const draftQty = ref<Record<string, number>>({});
const handledQty = ref<Record<string, number>>({});
const draftOpen = ref(false);
const activeDraftId = ref("");
const draftEditing = ref(false);
const draftEdits = ref<Record<string, number>>({});
const draftNotice = ref("");
const submitConfirm = ref(false);
const purchaseEditing = ref(false);
const arrivalDate = ref("");
const draftSubmitted = computed(() => draftRows.value[0]?.submitted === true);
let draftSequence = 0;
const groupOptions = [
  { value: "dispatch", label: "发货清单" },
  { value: "purchase", label: "采购清单" }
] as const;
const labels: Record<DemoTask["action"], string> = {
  dispatch: "发本地现货",
  purchase: "新增采购",
  followup: "催采购交期",
  verify: "先核数据"
};
const scopedTasks = computed(() => {
  const term = keyword.value.toLowerCase().trim();
  return tasks.value.filter(
    row =>
      (shop.value === "all" || row.shop === shop.value) &&
      `${row.product} ${row.sku} ${row.shop}`.toLowerCase().includes(term)
  );
});
const todo = computed(() =>
  scopedTasks.value.filter(
    row => row.state === "todo" && row.action !== "verify"
  )
);
const verifying = computed(() =>
  scopedTasks.value.filter(
    row => row.state === "todo" && row.action === "verify"
  )
);
const inProgress = computed(() =>
  scopedTasks.value.filter(row => row.state === "progress")
);
const cart = computed(() => tasks.value.filter(row => row.state === "cart"));
const viewOptions = computed(() => [
  { value: "todo" as const, label: "可办理", count: todo.value.length },
  { value: "verify" as const, label: "待核实", count: verifying.value.length },
  {
    value: "progress" as const,
    label: "办理进度",
    count: inProgress.value.length
  }
]);
const actionOptions = computed(() => [
  { value: "all", label: "全部动作", count: undefined },
  ...(["dispatch", "purchase", "followup"] as const).map(value => ({
    value,
    label: labels[value],
    count: todo.value.filter(row => row.action === value).length
  }))
]);
const shops = computed(() => [...new Set(tasks.value.map(row => row.shop))]);
const urgent = computed(
  () => todo.value.filter(row => row.priority === "urgent").length
);
const stockouts = computed(
  () => scopedTasks.value.filter(row => row.fba === 0).length
);
const displayed = computed(() => {
  const source =
    view.value === "todo"
      ? todo.value
      : view.value === "verify"
        ? verifying.value
        : inProgress.value;
  const priorities = { urgent: 0, today: 1, normal: 2 };
  return source
    .filter(
      row =>
        view.value !== "todo" ||
        actionFilter.value === "all" ||
        row.action === actionFilter.value
    )
    .sort(
      (a, b) =>
        Number(b.fba === 0) - Number(a.fba === 0) ||
        priorities[a.priority] - priorities[b.priority]
    );
});
const canDraft = computed(
  () =>
    cart.value.length > 0 &&
    cart.value.every(
      row =>
        Number.isInteger(draftQty.value[row.id]) &&
        draftQty.value[row.id] > 0 &&
        draftQty.value[row.id] <= (row.maxQty ?? 9999)
    )
);
const progressQty = computed(() =>
  cart.value.reduce((sum, row) => sum + (draftQty.value[row.id] || 0), 0)
);
const draftRows = computed(() =>
  tasks.value.filter(
    row =>
      row.state === "progress" &&
      row.receipt === activeDraftId.value &&
      selectable(row)
  )
);
const draftTotal = computed(() =>
  draftRows.value.reduce((sum, row) => sum + savedQuantity(row), 0)
);
const canSaveDraft = computed(
  () =>
    draftRows.value.length > 0 &&
    draftRows.value.every(
      row =>
        Number.isInteger(draftEdits.value[row.id]) &&
        draftEdits.value[row.id] > 0 &&
        draftEdits.value[row.id] <= (row.maxQty ?? 9999)
    ) &&
    draftRows.value.some(row => draftEdits.value[row.id] !== savedQuantity(row))
);
const notice = computed(() =>
  view.value === "verify"
    ? "先补齐依据再安排数量；待核实不等于需要采购。"
    : view.value === "progress"
      ? "查看草稿、模拟提交与交期跟进；提交采购不等于到货，提交发货不等于已发出。"
      : "按处理优先级排列。先办紧急项，再集中核对采购与发货。"
);

function selectable(row: DemoTask) {
  return row.action === "dispatch" || row.action === "purchase";
}
function savedQuantity(row: DemoTask) {
  return handledQty.value[row.id] ?? row.qty ?? 0;
}
function openDraft(row: DemoTask) {
  if (!row.receipt || row.state !== "progress" || !selectable(row)) return;
  activeDraftId.value = row.receipt;
  draftEdits.value = Object.fromEntries(
    draftRows.value.map(item => [item.id, savedQuantity(item)])
  );
  draftEditing.value = false;
  draftNotice.value = "";
  submitConfirm.value = false;
  draftOpen.value = true;
}
function cancelDraftEdit() {
  draftEdits.value = Object.fromEntries(
    draftRows.value.map(row => [row.id, savedQuantity(row)])
  );
  draftEditing.value = false;
  draftNotice.value = "已取消本次修改，保留原草稿数量。";
}
function saveDraft() {
  if (!canSaveDraft.value || draftSubmitted.value) return;
  draftRows.value.forEach(row => {
    handledQty.value[row.id] = draftEdits.value[row.id];
    row.note = `演示草稿 ${draftEdits.value[row.id]} 件已更新 · 待提交`;
  });
  draftEditing.value = false;
  draftNotice.value = "演示草稿已保存，仍待提交；关闭后可在办理进度再次查看。";
  feedback.value = `演示草稿 ${activeDraftId.value} 已更新，仍待提交。`;
}
function submitDraft() {
  if (!draftRows.value.length || draftSubmitted.value) return;
  draftRows.value.forEach(row => {
    row.submitted = true;
    row.note =
      row.action === "purchase"
        ? `模拟已提交采购 ${savedQuantity(row)} 件 · 待采购确认，未到货`
        : `模拟已提交发货 ${savedQuantity(row)} 件 · 待仓库处理，未发出`;
  });
  submitConfirm.value = false;
  draftNotice.value =
    "模拟提交成功。此演示未创建真实单据，可在办理进度查看结果。";
  feedback.value = `${activeDraftId.value} 模拟已提交，等待后续处理。`;
}
function rowClass({ row }: { row: DemoTask }) {
  return row.fba === 0 ? "is-stockout" : "";
}
function resetSelection() {
  table.value?.clearSelection();
  selected.value = [];
}
watch([view, shop, keyword, actionFilter], resetSelection);
function addRows(rows: DemoTask[]) {
  const added = rows.filter(row => row.state === "todo" && selectable(row));
  added.forEach(row => {
    draftQty.value[row.id] = row.qty ?? 0;
    row.state = "cart";
  });
  feedback.value = `已加入办理清单 ${added.length} 项。核对数量后可模拟生成草稿。`;
  resetSelection();
}
function removeRow(row: DemoTask) {
  row.state = "todo";
  delete draftQty.value[row.id];
}
function makeDraft() {
  if (!canDraft.value) return;
  const count = cart.value.length;
  const groups = groupOptions.filter(group =>
    cart.value.some(row => row.action === group.value)
  );
  for (const group of groups) {
    const receipt = `DEMO-${group.value === "dispatch" ? "SHIP" : "BUY"}-${++draftSequence}`;
    cart.value
      .filter(row => row.action === group.value)
      .forEach(row => {
        row.receipt = receipt;
        handledQty.value[row.id] = draftQty.value[row.id];
        row.note = `演示草稿 ${draftQty.value[row.id]} 件已生成 · 待提交`;
        row.state = "progress";
      });
  }
  feedback.value = `已模拟生成 ${groups.length} 份草稿，共 ${count} 项。可在「办理进度」查看。`;
  cartOpen.value = false;
  view.value = "progress";
}
function openFollowup(row: DemoTask, editing = false) {
  followup.value = row;
  purchaseEditing.value = editing;
  arrivalDate.value = row.arrivalDate || "";
  followupNote.value = row.followupNote || "";
  nextReview.value = row.reviewDate || "2026-10-29";
}
function saveFollowup() {
  if (!followup.value || !followupNote.value.trim() || !nextReview.value)
    return;
  followup.value.note = `${followupNote.value.trim()} · ${nextReview.value} 复查`;
  followup.value.followupNote = followupNote.value.trim();
  followup.value.reviewDate = nextReview.value;
  if (followup.value.action === "followup") {
    followup.value.arrivalDate = arrivalDate.value;
    followup.value.due = arrivalDate.value
      ? `${arrivalDate.value} 预计到本地仓`
      : "今天联系采购确认到仓日期";
    followup.value.reason = `已有采购 100 件，${arrivalDate.value ? `预计 ${arrivalDate.value} 到本地仓` : "交期待确认"}；FBA 恢复时间仍待确认。`;
  } else {
    followup.value.receipt = "DEMO-FOLLOWUP";
  }
  followup.value.state = "progress";
  feedback.value = "演示跟进记录已保存，已移入办理进度。未发送消息。";
  followup.value = null;
  view.value = "progress";
}
function resetDemo() {
  tasks.value = createDemoTasks();
  view.value = "todo";
  shop.value = "all";
  keyword.value = "";
  actionFilter.value = "all";
  cartOpen.value = false;
  followup.value = null;
  feedback.value = "";
  draftQty.value = {};
  handledQty.value = {};
  draftOpen.value = false;
  activeDraftId.value = "";
  draftEdits.value = {};
  draftSequence = 0;
  resetSelection();
}
function amount(value: number | null) {
  return value == null ? "待核实" : value.toLocaleString("zh-CN");
}
</script>

<template>
  <div class="restock-demo">
    <PageHeader title="我的今日备货" subtitle="10 月 28 日 · 演示运营">
      <el-button class="studio-ghost" @click="resetDemo">重置演示</el-button>
      <el-button class="studio-primary" @click="cartOpen = true"
        >办理清单<span class="button-count">{{ cart.length }}</span></el-button
      >
    </PageHeader>

    <div class="demo-label">
      <StatusBadge :dot="false">交互演示</StatusBadge
      ><span
        >9 个示例商品 · 数据与日期均为演示 ·
        操作仅在本页生效，不创建真实单据</span
      >
    </div>

    <SectionCard class="today-brief">
      <div class="brief-main">
        <div>
          <h3>
            {{
              urgent
                ? `今天先处理 ${urgent} 项紧急备货`
                : todo.length
                  ? `按计划安排 ${todo.length} 项备货事项`
                  : "当前范围暂无可办理事项"
            }}
          </h3>
          <p>
            发本地现货
            {{ todo.filter(row => row.action === "dispatch").length }} 项 ·
            新增采购
            {{ todo.filter(row => row.action === "purchase").length }} 项 ·
            催交期 {{ todo.filter(row => row.action === "followup").length }} 项
          </p>
        </div>
        <div class="brief-progress">
          <strong :class="{ 'urgent-text': stockouts > 0 }"
            >已断货 {{ stockouts }} 项</strong
          >
          <span
            >待核实 {{ verifying.length }} 项 · 已有记录
            {{ inProgress.length }} 项</span
          >
        </div>
      </div>
    </SectionCard>

    <div v-if="feedback" class="result-strip" role="status">
      <span>{{ feedback }}</span
      ><button v-if="cart.length" class="text-action" @click="cartOpen = true">
        打开办理清单</button
      ><button
        class="text-action"
        aria-label="收起操作提示"
        @click="feedback = ''"
      >
        收起
      </button>
    </div>

    <SectionCard flush class="queue-card">
      <div class="queue-heading">
        <SegmentedControl
          v-model="view"
          :options="viewOptions"
          aria-label="备货处理阶段"
        />
        <span class="order-hint">数量按店铺和搜索范围统计 · 已断货优先</span>
      </div>
      <div class="queue-toolbar">
        <SelectionBar
          v-if="selected.length"
          :count="selected.length"
          unit="项"
          @clear="resetSelection"
        >
          <el-button class="studio-primary" @click="addRows(selected)"
            >加入办理清单</el-button
          >
          <span class="selection-help">采购、发货将分开核对</span>
        </SelectionBar>
        <template v-else>
          <label
            >店铺<el-select
              v-model="shop"
              aria-label="筛选店铺"
              class="shop-select"
              ><el-option label="全部演示店铺" value="all" /><el-option
                v-for="name in shops"
                :key="name"
                :label="name"
                :value="name" /></el-select
          ></label>
          <label class="search-field"
            >商品<el-input
              v-model="keyword"
              clearable
              placeholder="搜索 SKU / 品名"
              aria-label="搜索商品"
          /></label>
          <span class="result-count">{{ displayed.length }} 项</span>
        </template>
      </div>
      <div v-if="view === 'todo'" class="action-filters">
        <button
          v-for="option in actionOptions"
          :key="option.value"
          :class="{ active: actionFilter === option.value }"
          :aria-pressed="actionFilter === option.value"
          @click="actionFilter = option.value"
        >
          {{ option.label
          }}<span v-if="option.count !== undefined">{{ option.count }}</span>
        </button>
      </div>
      <p class="queue-caption">{{ notice }}</p>

      <el-table
        ref="table"
        :data="displayed"
        row-key="id"
        class="studio-table demo-table"
        :row-class-name="rowClass"
        @selection-change="selected = $event"
      >
        <el-table-column
          v-if="view === 'todo'"
          type="selection"
          width="36"
          :selectable="selectable"
        />
        <el-table-column type="expand" width="32">
          <template #default="{ row }">
            <div class="row-evidence">
              <RestockDemoContext :row="row" />
              <details>
                <summary>其他判断依据</summary>
                <strong>判断依据 · 演示快照 10-28 09:59</strong>
                <p>{{ row.reason }}</p>
                <ul>
                  <li v-for="item in row.evidence" :key="item">{{ item }}</li>
                </ul>
              </details>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="商品 / 店铺" min-width="180"
          ><template #default="{ row }"
            ><div class="product-cell">
              <div class="product-title">
                <StatusBadge
                  :tone="
                    row.fba === 0 || row.priority === 'urgent'
                      ? 'danger'
                      : row.priority === 'today'
                        ? 'warning'
                        : 'neutral'
                  "
                  >{{
                    row.fba === 0
                      ? "已断货"
                      : row.priority === "urgent"
                        ? "紧急"
                        : row.priority === "today"
                          ? "今日"
                          : "常规"
                  }}</StatusBadge
                ><strong>{{ row.product }}</strong>
              </div>
              <span>{{ row.shop }} · {{ row.sku }}</span>
            </div></template
          ></el-table-column
        >
        <el-table-column
          :label="view === 'verify' ? '需要核实' : '下一步动作'"
          min-width="110"
          ><template #default="{ row }"
            ><div class="stack-cell">
              <strong>{{ labels[row.action] }}</strong
              ><span v-if="view === 'verify'">找{{ row.owner }}</span
              ><span v-else :class="{ 'urgent-text': row.fba === 0 }">{{
                row.fba === 0 ? "FBA 可售 0 件" : row.channel
              }}</span>
            </div></template
          ></el-table-column
        >
        <el-table-column
          :label="view === 'verify' ? '当前缺口' : '数量 / 货源'"
          min-width="140"
          ><template #default="{ row }"
            ><div class="stack-cell">
              <strong v-if="row.qty != null" class="quantity"
                >{{
                  amount(
                    view === "progress"
                      ? (handledQty[row.id] ?? row.qty)
                      : row.qty
                  )
                }}
                <small>件</small></strong
              ><strong v-else>{{
                row.action === "followup" ? "不新增采购" : "数量待确认"
              }}</strong
              ><span>{{ row.source }}</span>
            </div></template
          ></el-table-column
        >
        <el-table-column
          :label="view === 'progress' ? '办理状态' : '处理时间'"
          min-width="105"
          ><template #default="{ row }"
            ><div class="stack-cell">
              <strong
                :class="{
                  'urgent-text': row.priority === 'urgent' && view === 'todo'
                }"
                >{{
                  view === "progress"
                    ? !selectable(row)
                      ? "已记录跟进"
                      : row.submitted
                        ? "模拟已提交 · 待处理"
                        : "草稿待提交"
                    : row.due
                }}</strong
              ><span>{{
                view === "progress"
                  ? row.receipt
                  : row.priority === "urgent"
                    ? "优先安排"
                    : "按计划跟进"
              }}</span>
            </div></template
          ></el-table-column
        >
        <el-table-column
          :label="view === 'progress' ? '进度 / 后续安排' : '为什么要处理'"
          min-width="190"
          ><template #default="{ row }"
            ><div class="reason-cell">
              {{
                view === "progress"
                  ? row.note
                  : view === "verify"
                    ? row.verifyNeed
                    : row.reason
              }}
            </div></template
          ></el-table-column
        >
        <el-table-column label="办理" width="150"
          ><template #default="{ row }"
            ><template v-if="row.action === 'followup'">
              <button class="text-action row-action" @click="openFollowup(row)">
                查看采购
              </button>
              <button
                class="text-action row-action"
                @click="openFollowup(row, true)"
              >
                更新交期
              </button> </template
            ><button
              v-else-if="view === 'todo' && selectable(row)"
              class="text-action row-action"
              @click="addRows([row])"
            >
              加入{{ row.action === "dispatch" ? "发货" : "采购" }}清单</button
            ><button
              v-else-if="view !== 'progress'"
              class="text-action row-action"
              @click="openFollowup(row)"
            >
              {{ view === "verify" ? "记录核实安排" : "记录跟进" }}</button
            ><button
              v-else-if="selectable(row)"
              class="text-action row-action"
              @click="openDraft(row)"
            >
              {{ row.submitted ? "查看提交结果" : "查看草稿" }}</button
            ><button
              v-else
              class="text-action row-action"
              @click="openFollowup(row)"
            >
              查看跟进
            </button></template
          ></el-table-column
        >
        <template #empty
          ><EmptyState
            title="当前范围没有待处理项"
            description="可以切换分类、清除筛选，或查看办理清单。"
        /></template>
      </el-table>
      <template #footer
        ><div class="table-footer">
          <span
            >已展示当前范围 {{ displayed.length }} 项 · 商品与建议均为示例</span
          ><span>展开行可查看库存、日均与在途依据</span>
        </div></template
      >
    </SectionCard>

    <div v-if="cart.length" class="cart-dock">
      <div>
        <strong>办理清单 {{ cart.length }} 项</strong
        ><span>共 {{ progressQty }} 件 · 待核对，尚未生成草稿</span>
      </div>
      <el-button class="studio-primary" @click="cartOpen = true"
        >核对并生成草稿</el-button
      >
    </div>

    <el-drawer
      v-model="cartOpen"
      title="核对办理清单"
      class="studio-drawer restock-demo-drawer"
      size="min(820px, calc(100vw - 24px))"
      append-to-body
    >
      <p class="drawer-note">
        演示流程：调整本次数量 → 按采购、发货分别生成草稿。不会创建真实单据。
      </p>
      <EmptyState
        v-if="!cart.length"
        title="办理清单还是空的"
        description="从可办理列表中逐条加入，或勾选后批量加入。"
      />
      <template v-for="group in groupOptions" :key="group.value">
        <section
          v-if="cart.some(row => row.action === group.value)"
          class="cart-group"
        >
          <h3>
            {{ group.label
            }}<span
              >{{
                cart.filter(row => row.action === group.value).length
              }}
              项</span
            >
          </h3>
          <div
            v-for="row in cart.filter(row => row.action === group.value)"
            :key="row.id"
            class="cart-row"
          >
            <div class="cart-product">
              <strong>{{ row.product }}</strong
              ><span>{{ row.shop }} · {{ row.source }}</span
              ><span>{{ row.channel }} · {{ row.due }}</span>
            </div>
            <label
              >本次{{
                group.value === "dispatch" ? "发货" : "采购"
              }}量<el-input-number
                v-model="draftQty[row.id]"
                :min="1"
                :max="row.maxQty ?? 9999"
                :precision="0"
                :aria-label="`${row.product}本次数量`"
                controls-position="right"
            /></label>
            <button
              class="text-action"
              :aria-label="`移出${row.product}`"
              @click="removeRow(row)"
            >
              移出
            </button>
          </div>
        </section>
      </template>
      <template #footer
        ><div class="drawer-footer">
          <span>{{ cart.length }} 项 · {{ progressQty }} 件</span
          ><el-button class="studio-ghost" @click="cartOpen = false"
            >继续加品</el-button
          ><el-button
            class="studio-primary"
            :disabled="!canDraft"
            @click="makeDraft"
            >模拟生成草稿</el-button
          >
        </div></template
      >
    </el-drawer>

    <el-drawer
      v-model="draftOpen"
      :title="
        draftSubmitted
          ? '查看模拟提交结果'
          : draftEditing
            ? '修改演示草稿'
            : '查看演示草稿'
      "
      class="studio-drawer restock-demo-drawer"
      size="min(820px, calc(100vw - 24px))"
      append-to-body
    >
      <NoticeBar
        tone="info"
        :title="
          draftSubmitted ? '模拟已提交 · 等待后续处理' : '演示草稿 · 尚未提交'
        "
      >
        {{
          draftSubmitted
            ? "演示提交已完成，未创建真实单据。采购待确认、发货待仓库处理，不代表已到货或已发出。"
            : "核对商品与数量后可模拟提交；仅在本页演示，不连接真实采购或发货系统。"
        }}
      </NoticeBar>
      <FactList class="draft-summary">
        <FactItem :label="draftSubmitted ? '演示单编号' : '草稿编号'">{{
          activeDraftId
        }}</FactItem>
        <FactItem label="办理类型">{{
          draftRows[0]?.action === "purchase" ? "采购" : "发货"
        }}</FactItem>
        <FactItem label="已保存合计"
          >{{ draftRows.length }} 项 · {{ draftTotal }} 件</FactItem
        >
      </FactList>
      <p class="drawer-note">
        {{
          draftSubmitted
            ? "提交后本单只读；后续应跟踪采购确认或仓库处理。刷新或重置会恢复示例。"
            : "展示同一草稿的全部商品。修改本次数量会更新草稿，原始建议保留。"
        }}
      </p>
      <div v-for="row in draftRows" :key="row.id" class="cart-row">
        <div class="cart-product">
          <strong>{{ row.product }}</strong>
          <span>{{ row.shop }} · {{ row.sku }}</span>
          <span>{{ row.channel }} · {{ row.source }}</span>
          <span>原建议 {{ amount(row.qty) }} 件</span>
        </div>
        <label v-if="draftEditing"
          >草稿数量
          <el-input-number
            v-model="draftEdits[row.id]"
            :min="1"
            :max="row.maxQty ?? 9999"
            :precision="0"
            :aria-label="`${row.product}草稿数量`"
            controls-position="right"
          />
        </label>
        <div v-else class="stack-cell draft-quantity">
          <span>{{ draftSubmitted ? "提交数量" : "草稿数量" }}</span
          ><strong>{{ savedQuantity(row) }} 件</strong>
        </div>
      </div>
      <p v-if="draftNotice" class="draft-notice" role="status">
        {{ draftNotice }}
      </p>
      <NoticeBar v-if="submitConfirm" tone="info" title="确认本次模拟提交">
        {{ draftRows[0]?.action === "purchase" ? "采购" : "发货" }} ·
        {{ draftRows.length }} 项 ·
        {{ draftTotal }} 件。确认后本单只读，不会向真实系统提交。
      </NoticeBar>
      <template #footer>
        <div class="drawer-footer">
          <template v-if="draftEditing">
            <el-button class="studio-ghost" @click="cancelDraftEdit"
              >取消修改</el-button
            >
            <el-button
              class="studio-primary"
              :disabled="!canSaveDraft"
              @click="saveDraft"
              >保存演示草稿</el-button
            >
          </template>
          <template v-else-if="submitConfirm">
            <el-button class="studio-ghost" @click="submitConfirm = false"
              >返回核对</el-button
            >
            <el-button class="studio-primary" @click="submitDraft"
              >确认模拟提交</el-button
            >
          </template>
          <template v-else>
            <el-button class="studio-ghost" @click="draftOpen = false"
              >返回办理进度</el-button
            >
            <el-button
              v-if="!draftSubmitted"
              class="studio-ghost"
              @click="
                draftEditing = true;
                draftNotice = '';
              "
              >修改草稿</el-button
            >
            <el-button
              v-if="!draftSubmitted"
              class="studio-primary"
              @click="submitConfirm = true"
              >模拟提交{{
                draftRows[0]?.action === "purchase" ? "采购" : "发货"
              }}</el-button
            >
          </template>
        </div>
      </template>
    </el-drawer>

    <el-drawer
      :model-value="Boolean(followup)"
      :title="
        followup?.action === 'verify'
          ? '记录核实安排'
          : purchaseEditing
            ? '更新采购交期'
            : '查看采购与物流'
      "
      class="studio-drawer restock-demo-drawer"
      size="min(560px, calc(100vw - 24px))"
      append-to-body
      @update:model-value="!$event && (followup = null)"
    >
      <template v-if="followup"
        ><h3>{{ followup.product }} · {{ followup.shop }}</h3>
        <p class="drawer-note">{{ followup.verifyNeed || followup.reason }}</p>
        <RestockDemoContext
          v-if="followup.action === 'followup' && !purchaseEditing"
          :row="followup" />
        <p v-if="followup.followupNote && !purchaseEditing" class="drawer-note">
          最近跟进：{{ followup.followupNote }} · {{ followup.reviewDate }} 复查
        </p>
        <template v-if="followup.action === 'verify' || purchaseEditing">
          <p>
            核实对象：{{
              followup.owner
            }}。记录安排后移入办理进度，仍保留待核事实。
          </p>
          <label v-if="followup.action === 'followup'" class="followup-field"
            >预计到本地仓<el-date-picker
              v-model="arrivalDate"
              type="date"
              value-format="YYYY-MM-DD"
              placeholder="未确认可留空"
            /><span class="drawer-note"
              >只更新本地仓到仓预期，不直接推定 FBA 可售日期。</span
            ></label
          >
          <label class="followup-field"
            >跟进记录<el-input
              v-model="followupNote"
              type="textarea"
              :rows="4"
              placeholder="例如：已向采购确认发货时间，明天回查物流。" /></label
          ><label class="followup-field"
            >下次复查<el-date-picker
              v-model="nextReview"
              type="date"
              value-format="YYYY-MM-DD"
              :clearable="false"
              placeholder="选择复查日期"
          /></label>
          <p class="drawer-note">
            仅保存本页演示记录，不发送通知，不把待核项转成采购建议。
          </p>
          <details v-if="followup.action === 'followup'">
            <summary>查看历史采购、物流与销售依据</summary>
            <RestockDemoContext :row="followup" /></details></template
      ></template>
      <template #footer
        ><el-button class="studio-ghost" @click="followup = null"
          >取消</el-button
        ><el-button
          v-if="followup?.action === 'followup' && !purchaseEditing"
          class="studio-primary"
          @click="purchaseEditing = true"
          >更新交期</el-button
        ><el-button
          v-else
          class="studio-primary"
          :disabled="!followupNote.trim() || !nextReview"
          @click="saveFollowup"
          >{{
            followup?.action === "followup" ? "保存演示交期" : "保存演示记录"
          }}</el-button
        ></template
      >
    </el-drawer>
  </div>
</template>

<style scoped lang="scss">
.restock-demo {
  display: grid;
  gap: 16px;
  min-width: 0;
  padding-bottom: 84px;
  font-size: var(--text-base);
  color: var(--ink-strong);
}

.restock-demo :deep(.portal-page-header) {
  margin-bottom: 0;
}

.button-count {
  margin-left: 10px;
  font-variant-numeric: tabular-nums;
}

.demo-label {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.brief-main {
  display: flex;
  gap: 24px;
  align-items: center;
  justify-content: space-between;
}

.brief-main h3 {
  margin: 0 0 8px;
  font-size: var(--text-lg);
  font-weight: 650;
}

.brief-main p {
  margin: 0;
  font-size: var(--text-base);
  color: var(--ink-muted);
}

.brief-progress {
  display: flex;
  flex-shrink: 0;
  flex-direction: column;
  gap: 2px;
  color: var(--ink-muted);
  text-align: right;
}

.brief-progress strong {
  font-size: var(--text-xl);
  font-variant-numeric: tabular-nums;
  color: var(--ink-strong);
}

.brief-progress strong span {
  font-size: var(--text-md);
  font-weight: 400;
  color: var(--ink-muted);
}

.brief-progress strong.urgent-text {
  color: var(--danger-ink);
}

.result-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  padding: 12px 16px;
  color: var(--success-ink);
  background: var(--success-bg);
  border-radius: var(--radius-control);
}

.result-strip > span {
  flex: 1;
}

.queue-heading {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--line);
}

.order-hint,
.result-count,
.selection-help,
.table-footer {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.queue-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
  min-height: 60px;
  padding: 10px 16px;
}

.queue-toolbar > label {
  display: flex;
  gap: 10px;
  align-items: center;
  font-size: var(--text-base);
  white-space: nowrap;
}

.shop-select {
  width: 180px;
}

.search-field {
  width: 300px;
  max-width: 100%;
}

.result-count {
  margin-left: auto;
}

.action-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0 16px 10px;
}

.action-filters button {
  display: inline-flex;
  gap: 10px;
  align-items: center;
  padding: 7px 12px;
  font-size: var(--text-base);
  color: var(--ink-body);
  cursor: pointer;
  background: transparent;
  border: 1px solid transparent;
  border-radius: var(--radius-control);
}

.action-filters button:hover {
  background: var(--surface-sunken);
}

.action-filters button.active {
  font-weight: 600;
  color: var(--brand-ink);
  background: var(--brand-50);
  border-color: var(--brand-200);
}

.action-filters button span {
  font-variant-numeric: tabular-nums;
}

.queue-caption {
  padding: 0 16px 10px;
  margin: 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.demo-table {
  width: 100%;
}

.demo-table :deep(.el-table__cell) {
  padding: 12px 0;
  font-size: var(--text-base);
  border-bottom-color: var(--line-strong);
}

.demo-table :deep(.el-table__header .el-table__cell) {
  padding: 10px 0;
  font-weight: 500;
  color: var(--ink-muted);
}

.demo-table :deep(.cell) {
  line-height: 1.5;
}

.demo-table :deep(tr.is-stockout > td.el-table__cell) {
  background: var(--danger-bg);
}

.demo-table :deep(tr.is-stockout > td.el-table__cell:first-child) {
  box-shadow: inset 3px 0 var(--danger);
}

.demo-table :deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}

.product-cell,
.stack-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.product-title {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 8px;
  align-items: center;
}

.product-cell strong {
  font-size: var(--text-md);
  font-weight: 600;
}

.product-cell span,
.stack-cell > span {
  font-size: var(--text-reading);
  color: var(--ink-muted);
  overflow-wrap: anywhere;
}

.stack-cell strong {
  font-weight: 600;
}

.stack-cell .quantity {
  font-size: var(--text-md);
  font-variant-numeric: tabular-nums;
}

.quantity small {
  font-size: var(--text-base);
  font-weight: 400;
}

.urgent-text {
  color: var(--danger-ink);
}

.reason-cell {
  max-width: 34em;
  line-height: 1.65;
}

.text-action {
  padding: 5px 6px;
  font: inherit;
  color: var(--ink-muted);
  cursor: pointer;
  background: none;
  border: 0;
  border-radius: var(--radius-control);
}

.text-action:hover {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}

.text-action:focus-visible,
.action-filters button:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 2px;
}

.row-action {
  font-size: var(--text-base);
  font-weight: 600;
  text-align: left;
}

.row-evidence {
  padding: 20px 28px;
  font-size: var(--text-base);
  background: var(--surface-sunken);
}

.row-evidence ul {
  padding-left: 20px;
  margin: 10px 0;
  line-height: 1.9;
}

.row-evidence p {
  margin: 16px 0 0;
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.table-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: space-between;
}

.cart-dock {
  position: sticky;
  bottom: 16px;
  z-index: 10;
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  justify-content: space-between;
  padding: 14px 20px;
  background: var(--surface-panel);
  border: 1px solid var(--line-strong);
  border-radius: var(--radius-card);
  box-shadow: var(--shadow-3);
}

.cart-dock > div {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
}

.cart-dock span {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.drawer-note {
  font-size: var(--text-reading);
  line-height: 1.8;
  color: var(--ink-muted);
}

.draft-summary {
  margin-top: 20px;
}

.draft-summary :deep(.pf-label),
.draft-summary :deep(.pf-value) {
  font-size: var(--text-base);
}

.draft-quantity {
  grid-column: 2 / -1;
  min-width: 125px;
}

.draft-notice {
  font-size: var(--text-base);
  color: var(--success-ink);
}

.cart-group {
  margin-top: 24px;
}

.cart-group h3 {
  display: flex;
  gap: 10px;
  align-items: baseline;
  padding-bottom: 12px;
  margin: 0;
  font-size: var(--text-md);
  border-bottom: 1px solid var(--line);
}

.cart-group h3 span {
  font-size: var(--text-reading);
  font-weight: 400;
  color: var(--ink-muted);
}

.cart-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  gap: 18px;
  align-items: center;
  padding: 18px 0;
  border-bottom: 1px solid var(--line);
}

.cart-product {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cart-product strong {
  font-size: var(--text-md);
}

.cart-product span {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}

.cart-row label {
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: var(--text-reading);
}

.cart-row :deep(.el-input-number) {
  width: 125px;
}

.drawer-footer {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
}

.drawer-footer > span {
  margin-right: auto;
}

.followup-field {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin: 24px 0;
  font-size: var(--text-base);
}

@media (width <= 760px) {
  .restock-demo {
    gap: 12px;
  }

  .brief-main {
    flex-direction: column;
    gap: 12px;
    align-items: flex-start;
  }

  .brief-progress {
    align-items: flex-start;
    text-align: left;
  }

  .brief-main h3 {
    line-height: 1.6;
  }

  .order-hint {
    display: none;
  }

  .queue-toolbar > label {
    width: 100%;
  }

  .queue-toolbar .el-select {
    width: 100%;
  }

  .cart-row {
    grid-template-columns: minmax(0, 1fr) auto;
  }

  .cart-product {
    grid-column: 1 / -1;
  }

  .cart-dock > div {
    gap: 6px;
  }

  .cart-dock > .el-button {
    width: 100%;
  }
}
</style>
