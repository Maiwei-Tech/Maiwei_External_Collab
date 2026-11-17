<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Grid, List, Refresh, Search, Upload } from "@element-plus/icons-vue";
import {
  assignBatch,
  assignTask,
  getTasks,
  type Meta,
  type Staff,
  type Performance,
  type Scope,
  type Task,
  type TaskStatus,
  type TaskPage
} from "@/api/supply-chain";
import EmptyState from "@/components/portal/EmptyState.vue";
import AssetImage from "./AssetImage.vue";
import TaskCard from "./TaskCard.vue";
import {
  canAssignTask,
  uploadTime,
  displayValue,
  lingxingLabel,
  registrationAlert,
  errorMessage,
  localToday,
  quickStatusesFor,
  RequestGate,
  sourceLabel,
  statusLabels,
  taskStatusLabel,
  statusTone,
  writebackLabels
} from "./logic";
import type { QueueViewState } from "./logic";

const props = defineProps<{
  meta: Meta;
  scope: Scope;
  revision: number;
  staffId?: number;
  performance?: Performance | null;
  query?: string;
  previewPerson?: Staff | null;
  initialState?: QueueViewState;
}>();
const emit = defineEmits<{
  open: [id: number];
  changed: [];
  upload: [];
  staffChange: [id: number | undefined];
  loaded: [data: TaskPage | null];
}>();
const display = ref(props.initialState?.display || "cards");
const quickStatuses = quickStatusesFor(props.scope);
const filters = reactive({
  q: props.initialState?.q ?? props.query ?? "",
  status:
    props.initialState?.status ??
    (props.scope === "all" ? "pending_assignment" : ""),
  assignee_id: props.initialState?.assignee_id ?? props.staffId,
  page: props.initialState?.page ?? 1,
  page_size: props.initialState?.page_size ?? 20
});
const searchDraft = ref(filters.q);
const data = ref<TaskPage | null>(null);
const loading = ref(false);
const error = ref("");
const selected = ref<Task[]>([]);
const assigneeId = ref<number>();
const dueDate = ref<string | null>(null);
const reason = ref("");
const assignmentOptions = ref(false);
const assigning = ref(false);
const gate = new RequestGate();
let alive = true;
const manager = computed(
  () => !props.previewPerson && props.scope === "all" && props.meta.can_manage
);
const selectedItems = computed(() =>
  selected.value.map(({ id, version }) => ({ id, version }))
);
const selectableItems = computed(() =>
  (data.value?.items || []).filter(selectable)
);
const allSelected = computed(
  () =>
    selectableItems.value.length > 0 &&
    selected.value.length === selectableItems.value.length
);
function selectable(row: Task) {
  return (
    !props.previewPerson &&
    props.meta.staff.length > 0 &&
    canAssignTask(row, props.meta, props.scope)
  );
}
function toggleTask(row: Task, checked: boolean) {
  if (loading.value || assigning.value || error.value || !selectable(row))
    return;
  const current = data.value?.items.find(
    item => item.id === row.id && item.version === row.version
  );
  if (!current) return;
  selected.value = selected.value.filter(item => item.id !== row.id);
  if (checked) selected.value.push(current);
}
function togglePage(checked: boolean) {
  if (loading.value || assigning.value || error.value) return;
  selected.value = checked ? [...selectableItems.value] : [];
}
async function load() {
  const request = gate.begin();
  loading.value = true;
  error.value = "";
  data.value = null;
  emit("loaded", null);
  selected.value = [];
  try {
    const result = await getTasks(
      {
        ...filters,
        q: filters.q || undefined,
        status: filters.status || undefined,
        scope: props.scope,
        preview_user_id: props.previewPerson?.id
      },
      request.signal
    );
    if (!request.current()) return;
    if (
      !result.items.length &&
      result.total > 0 &&
      filters.page > Math.ceil(result.total / filters.page_size)
    ) {
      filters.page = Math.max(1, Math.ceil(result.total / filters.page_size));
      return;
    }
    data.value = result;
    emit("loaded", result);
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
function search() {
  filters.page = 1;
  filters.q = searchDraft.value.trim();
}
function applySearch(value: string) {
  filters.page = 1;
  searchDraft.value = value.trim();
  filters.q = value.trim();
}
function snapshot(): QueueViewState {
  return { ...filters, display: display.value };
}
defineExpose({ snapshot });
function changeStatus(status: string) {
  filters.page = 1;
  filters.status = status;
}
async function assignInline(row: Task, assignee: number) {
  if (
    assigning.value ||
    loading.value ||
    error.value ||
    selected.value.length ||
    !manager.value ||
    !selectable(row)
  )
    return;
  const person = props.meta.staff.find(item => item.id === assignee);
  const pageSnapshot = data.value;
  const current = pageSnapshot?.items.find(
    item => item.id === row.id && item.version === row.version
  );
  if (!person || !current) return;
  const id = row.id;
  const payload = {
    assignee_id: person.id,
    version: row.version
  };
  assigning.value = true;
  try {
    await ElMessageBox.confirm(
      `将 ${row.sku} 分配给 ${person.name}？保留原交付日期：${row.due_date || "未设定"}`,
      "确认分配",
      {
        type: "warning",
        confirmButtonText: "确认分配",
        cancelButtonText: "取消"
      }
    );
    if (
      !alive ||
      loading.value ||
      data.value !== pageSnapshot ||
      !manager.value ||
      !selectable(current) ||
      current.version !== payload.version ||
      !props.meta.staff.some(item => item.id === payload.assignee_id)
    )
      return;
    await assignTask(id, payload);
    if (!alive) return;
    ElMessage.success("已分配，正在刷新任务状态");
    emit("changed");
    await load();
  } catch (e) {
    if (alive && e !== "cancel" && e !== "close") {
      error.value = errorMessage(e);
      selected.value = [];
      data.value = null;
      emit("loaded", null);
    }
  } finally {
    if (alive) assigning.value = false;
  }
}
async function assign() {
  if (
    assigning.value ||
    loading.value ||
    error.value ||
    !manager.value ||
    !selectedItems.value.length
  )
    return;
  if (!props.meta.staff.some(person => person.id === assigneeId.value))
    return void ElMessage.warning("请选择有效的供应链员工");
  if (dueDate.value && dueDate.value < localToday())
    return void ElMessage.warning("交付日期不能早于今天");
  const pageSnapshot = data.value;
  if (!pageSnapshot) return;
  const items = selectedItems.value.map(item => ({ ...item }));
  if (
    items.some(
      item =>
        !pageSnapshot.items.some(
          current =>
            current.id === item.id &&
            current.version === item.version &&
            selectable(current)
        )
    )
  )
    return;
  const payload = {
    items,
    assignee_id: assigneeId.value,
    ...(dueDate.value ? { due_date: dueDate.value } : {}),
    reason: reason.value.trim()
  };
  assigning.value = true;
  try {
    await ElMessageBox.confirm(
      `将选中的 ${items.length} 个 SKU 分配给 ${props.meta.staff.find(person => person.id === payload.assignee_id)?.name}？${payload.due_date ? `交付日期统一改为 ${payload.due_date}` : "保留原交付日期"}`,
      "确认批量分配",
      {
        type: "warning",
        confirmButtonText: "确认分配",
        cancelButtonText: "取消"
      }
    );
    if (
      !alive ||
      loading.value ||
      data.value !== pageSnapshot ||
      !manager.value ||
      !props.meta.staff.some(person => person.id === payload.assignee_id) ||
      items.some(
        item =>
          !pageSnapshot.items.some(
            current =>
              current.id === item.id &&
              current.version === item.version &&
              selectable(current)
          )
      )
    )
      return;
    const result = await assignBatch(payload);
    if (!alive) return;
    ElMessage.success(`已分配 ${result.assigned} 个 SKU，正在刷新任务状态`);
    selected.value = [];
    emit("changed");
    await load();
  } catch (e) {
    if (alive && e !== "cancel" && e !== "close") {
      error.value = errorMessage(e);
      selected.value = [];
      data.value = null;
      emit("loaded", null);
    }
  } finally {
    if (alive) assigning.value = false;
  }
}
watch(
  () => props.query,
  value => {
    if (value !== undefined) applySearch(value);
  }
);
watch(
  () => props.staffId,
  id => {
    filters.assignee_id = id;
    filters.page = 1;
  }
);
watch(
  () => filters.assignee_id,
  id => emit("staffChange", id)
);
watch(
  () => [filters.status, filters.assignee_id, filters.q, filters.page_size],
  () => {
    filters.page = 1;
  }
);
watch(
  () => [
    props.scope,
    props.previewPerson?.id,
    props.revision,
    ...Object.values(filters)
  ],
  load,
  {
    immediate: true
  }
);
onBeforeUnmount(() => {
  alive = false;
  gate.cancel();
});
</script>

<template>
  <section class="sc-queue">
    <div class="sc-queue-heading">
      <div class="sc-context-title">
        <h3>
          {{
            previewPerson
              ? `${previewPerson.name} · 寻源任务`
              : manager
                ? `${filters.status ? statusLabels[filters.status] : "全部任务"} · ${data?.total ?? "--"} 个 SKU`
                : scope === "created"
                  ? "我的开品需求"
                  : scope === "review"
                    ? "待我审核"
                    : scope === "revision"
                      ? "待我修改"
                      : scope === "registration"
                        ? "待处理录入"
                        : scope === "references"
                          ? "收到的参考"
                          : "我的寻源任务"
          }}
        </h3>
        <el-tag v-if="previewPerson" type="info" effect="plain"
          >只读查看</el-tag
        >
      </div>
      <span v-if="!manager" class="sc-muted">{{
        data ? `${data.total} 个 SKU` : "正在读取"
      }}</span>
    </div>
    <div class="sc-queue-toolbar" :inert="assigning">
      <el-input
        v-if="props.query === undefined"
        v-model="searchDraft"
        placeholder="搜索 SKU / 产品名称"
        clearable
        aria-label="搜索SKU或产品名称"
        @keyup.enter="search"
        @clear="search"
        ><template #append
          ><el-button
            :icon="Search"
            aria-label="搜索"
            @click="search" /></template
      ></el-input>
      <el-select
        v-if="manager"
        v-model="filters.assignee_id"
        placeholder="全部员工"
        clearable
        filterable
        aria-label="按员工筛选"
        ><el-option
          v-for="person in meta.staff"
          :key="person.id"
          :value="person.id"
          :label="person.name"
      /></el-select>
      <el-select
        v-if="!['review', 'registration', 'references'].includes(scope)"
        :model-value="filters.status"
        class="sc-status-filter"
        placeholder="全部状态"
        aria-label="任务状态"
        @change="changeStatus(String($event))"
      >
        <el-option value="" label="全部状态" />
        <el-option
          v-for="(label, status) in statusLabels"
          :key="status"
          :value="status"
          :label="
            data?.counts[status] === undefined
              ? label
              : `${label} · ${data.counts[status]}`
          "
        />
      </el-select>
      <el-tooltip content="刷新任务"
        ><el-button
          :icon="Refresh"
          :loading="loading"
          aria-label="刷新任务"
          @click="load"
      /></el-tooltip>
    </div>
    <el-radio-group
      v-if="scope !== 'registration'"
      :model-value="filters.status"
      class="sc-status-tabs"
      aria-label="任务快捷状态"
      @change="changeStatus(String($event))"
    >
      <el-radio-button
        v-for="status in quickStatuses"
        :key="status"
        :value="status"
        ><span>{{ status ? statusLabels[status] : "全部" }}</span
        ><span class="sc-count">{{
          data
            ? status
              ? (data.counts[status] ?? 0)
              : Object.values(data.counts).reduce((a, b) => a + b, 0)
            : "--"
        }}</span></el-radio-button
      >
    </el-radio-group>
    <div v-if="manager && performance?.items.length" class="sc-workload-strip">
      <span class="sc-muted">在手负载</span>
      <button
        v-for="person in performance.items"
        :key="person.user_id"
        :class="{ active: filters.assignee_id === person.user_id }"
        :aria-pressed="filters.assignee_id === person.user_id"
        @click="
          filters.assignee_id =
            filters.assignee_id === person.user_id ? undefined : person.user_id
        "
      >
        <strong>{{ person.name }}</strong
        ><span>{{ person.workload }} 待完成</span
        ><span v-if="person.pending_review" class="sc-warning"
          >{{ person.pending_review }} 待审核</span
        >
      </button>
    </div>
    <div
      v-if="!manager"
      class="sc-queue-summary"
      :inert="loading || assigning || !!error"
    >
      <div class="sc-queue-selection">
        <el-checkbox
          v-if="manager && meta.staff.length"
          :model-value="allSelected"
          :indeterminate="selected.length > 0 && !allSelected"
          :disabled="!selectableItems.length"
          @change="togglePage(Boolean($event))"
          >本页可分配</el-checkbox
        >
        <span class="sc-muted" role="status">{{
          loading
            ? "正在加载任务"
            : data
              ? `共 ${data.total} 个 SKU`
              : "任务暂不可用"
        }}</span>
      </div>
      <el-radio-group
        v-model="display"
        class="sc-view-toggle"
        aria-label="任务显示方式"
      >
        <el-tooltip content="卡片视图"
          ><el-radio-button value="cards" aria-label="卡片视图"
            ><el-icon><Grid /></el-icon
            ><span class="sc-visually-hidden">卡片视图</span></el-radio-button
          ></el-tooltip
        >
        <el-tooltip content="表格视图"
          ><el-radio-button value="table" aria-label="表格视图"
            ><el-icon><List /></el-icon
            ><span class="sc-visually-hidden">表格视图</span></el-radio-button
          ></el-tooltip
        >
      </el-radio-group>
    </div>
    <el-alert
      v-if="manager && !meta.staff.length"
      title="暂无可分配人员，请先配置供应链菜单权限"
      type="warning"
      :closable="false"
    />
    <div
      v-if="manager"
      class="sc-batch"
      :inert="loading || assigning || !!error"
    >
      <el-checkbox
        :model-value="allSelected"
        :indeterminate="selected.length > 0 && !allSelected"
        :disabled="!selectableItems.length"
        @change="togglePage(Boolean($event))"
        >选择当前页</el-checkbox
      >
      <span class="sc-muted">已选 {{ selected.length }} 个任务</span>
      <el-select
        v-model="assigneeId"
        filterable
        placeholder="分配给"
        aria-label="批量分配员工"
        :disabled="!meta.staff.length"
        ><el-option
          v-for="person in meta.staff"
          :key="person.id"
          :value="person.id"
          :label="person.name"
      /></el-select>
      <el-button
        type="primary"
        :loading="assigning"
        :disabled="!selected.length || !assigneeId || !meta.staff.length"
        @click="assign"
        >确认分配</el-button
      >
      <el-button :disabled="!selected.length" @click="selected = []"
        >清空选择</el-button
      >
      <el-button
        text
        :aria-expanded="assignmentOptions"
        @click="assignmentOptions = !assignmentOptions"
        >交期 / 备注</el-button
      >
      <el-radio-group
        v-model="display"
        class="sc-view-toggle"
        aria-label="任务显示方式"
      >
        <el-tooltip content="卡片视图"
          ><el-radio-button value="cards" aria-label="卡片视图"
            ><el-icon><Grid /></el-icon
            ><span class="sc-visually-hidden">卡片视图</span></el-radio-button
          ></el-tooltip
        >
        <el-tooltip content="表格视图"
          ><el-radio-button value="table" aria-label="表格视图"
            ><el-icon><List /></el-icon
            ><span class="sc-visually-hidden">表格视图</span></el-radio-button
          ></el-tooltip
        >
      </el-radio-group>
      <div v-if="assignmentOptions" class="sc-assignment-options">
        <el-date-picker
          v-model="dueDate"
          type="date"
          value-format="YYYY-MM-DD"
          placeholder="交付日期（留空保留）"
          aria-label="批量交付日期"
        />
        <el-input
          v-model="reason"
          maxlength="1000"
          placeholder="分配备注（选填）"
          aria-label="分配备注"
        />
      </div>
    </div>
    <el-alert
      v-if="error"
      :title="error"
      type="error"
      :closable="false"
      class="sc-feedback"
      ><template #default
        ><el-button text @click="load">重新加载</el-button></template
      ></el-alert
    >
    <div
      v-loading="loading || assigning"
      :inert="loading || assigning || !!error"
      class="sc-table-region"
      :aria-busy="loading || assigning"
    >
      <template v-if="display === 'cards'">
        <div v-if="loading" class="sc-card-grid" aria-label="正在加载产品任务">
          <div v-for="n in 3" :key="n" class="sc-task-skeleton">
            <el-skeleton animated :rows="5" />
          </div>
        </div>
        <div v-else-if="data?.items.length" class="sc-card-grid">
          <TaskCard
            v-for="task in data.items"
            :key="`${task.id}:${task.version}`"
            :task="task"
            :staff="meta.staff"
            :can-assign="selectable(task)"
            :selected="selected.some(item => item.id === task.id)"
            :selection-active="selected.length > 0"
            @open="emit('open', $event)"
            @select="toggleTask"
            @assign="assignInline"
          />
        </div>
        <EmptyState
          v-else
          :title="error ? '任务暂不可用' : '暂无符合条件的任务'"
        >
          <el-button
            v-if="meta.can_import && !error"
            type="primary"
            :icon="Upload"
            @click="emit('upload')"
            >上传产品表</el-button
          >
        </EmptyState>
      </template>
      <el-table v-else :data="data?.items || []" row-key="id">
        <el-table-column v-if="manager && meta.staff.length" width="44"
          ><template #default="{ row }"
            ><el-checkbox
              :model-value="selected.some(item => item.id === row.id)"
              :disabled="!selectable(row)"
              :aria-label="`选择 ${row.sku}`"
              @change="toggleTask(row, Boolean($event))" /></template
        ></el-table-column>
        <el-table-column label="产品" min-width="260">
          <template #default="{ row }"
            ><div class="sc-product-row">
              <AssetImage
                :asset-id="row.image_asset_id"
                :fallback-src="row.source_data?.main_image_url"
                :alt="row.product_name"
              />
              <div>
                <button class="sc-link" @click="emit('open', row.id)">
                  {{ row.product_name || row.sku }}
                </button>
                <div class="sc-mono">{{ row.sku }}</div>
                <el-tag
                  :type="
                    row.lingxing_status === 'uploaded' ? 'success' : 'info'
                  "
                  >{{ lingxingLabel(row.lingxing_status) }}</el-tag
                >
                <el-tag
                  v-if="registrationAlert(row.registration_status)"
                  size="small"
                  type="danger"
                  >{{ registrationAlert(row.registration_status) }}</el-tag
                >
                <span class="sc-muted">{{
                  sourceLabel(row.source_data?.match_state)
                }}</span>
              </div>
            </div></template
          >
        </el-table-column>
        <el-table-column label="状态" width="132"
          ><template #default="{ row }"
            ><el-tag :type="statusTone(row.status)">{{
              taskStatusLabel(row)
            }}</el-tag></template
          ></el-table-column
        >
        <el-table-column prop="requester_name" label="提交人" min-width="100" />
        <el-table-column label="上传时间" min-width="180">
          <template #default="{ row }">{{
            uploadTime(row.uploaded_at)
          }}</template>
        </el-table-column>
        <el-table-column label="寻源员工" min-width="105"
          ><template #default="{ row }">{{
            row.assignee_name || "待分配"
          }}</template></el-table-column
        >
        <el-table-column label="交付日期" min-width="120"
          ><template #default="{ row }">{{
            row.due_date || "未设定"
          }}</template></el-table-column
        >
        <el-table-column label="资料同步" min-width="120"
          ><template #default="{ row }">{{
            [2, 3].includes(row.workflow_version)
              ? lingxingLabel(row.lingxing_status)
              : writebackLabels[row.writeback_status] || "未回写"
          }}</template></el-table-column
        >
        <el-table-column label="更新时间" min-width="170"
          ><template #default="{ row }">{{
            displayValue(row.updated_at?.replace("T", " ").slice(0, 16))
          }}</template></el-table-column
        >
        <el-table-column label="操作" width="80" fixed="right"
          ><template #default="{ row }"
            ><el-button text @click="emit('open', row.id)"
              >查看</el-button
            ></template
          ></el-table-column
        >
        <template #empty
          ><EmptyState
            :title="
              loading ? '加载中' : error ? '任务暂不可用' : '暂无符合条件的任务'
            "
        /></template>
      </el-table>
      <el-pagination
        v-if="data"
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        :page-sizes="[20, 50, 100]"
        :total="data.total"
        layout="total, sizes, prev, pager, next"
        class="sc-pagination"
      />
    </div>
  </section>
</template>
