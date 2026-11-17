<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import UrgencyAssigneeSelect from "./UrgencyAssigneeSelect.vue";
import { getCurrentUserInfo } from "@/api/user";
import { createRequestId } from "@/utils/requestId";
import {
  cancelPoUrgency,
  listPoUrgencies,
  markPoUrgency,
  getUrgencyRequest,
  searchUrgencyOrders,
  type PoUrgency,
  type UrgencyOrder,
  type UrgencySelection
} from "@/api/warehouse-urgency";

const props = defineProps<{ query: string }>();
const emit = defineEmits<{ changed: [] }>();
const rows = ref<UrgencyOrder[]>([]);
const flags = ref<PoUrgency[]>([]);
const selected = ref<UrgencyOrder[]>([]);
const loading = ref(false);
const error = ref("");
const feedback = ref("");
const history = ref(false);
const offset = ref(0);
const more = ref(false);
const drawer = ref(false);
const saving = ref(false);
const reason = ref("");
const formError = ref("");
const assigneeId = ref<number | null>(null);
const workId = ref<number | null>(null);
const workDialog = ref(false);
const requestPending = ref<{
  orders: UrgencySelection[];
  reason: string;
  assignee_id: number | null;
  request_id: string;
} | null>(null);
const retryable = ref(false);
const storageError = ref("");
let requestKey = "";
async function restoreRequest() {
  const who = await getCurrentUserInfo();
  if (!who.success || !who.data.username) throw new Error("请先核对登录状态");
  const nextKey = `warehouse-po-urgency:${who.data.username}:request`;
  if (nextKey === requestKey && !storageError.value) return;
  requestKey = nextKey;
  try {
    requestPending.value = JSON.parse(
      sessionStorage.getItem(requestKey) || "null"
    );
    storageError.value = "";
  } catch {
    storageError.value =
      "浏览器无法读取原请求，请恢复存储后重试；尚未提交新请求。";
  }
}
function rememberRequest(value: typeof requestPending.value) {
  try {
    if (value) sessionStorage.setItem(requestKey, JSON.stringify(value));
    else sessionStorage.removeItem(requestKey);
    requestPending.value = value;
    storageError.value = "";
    return true;
  } catch {
    storageError.value = "浏览器无法保留本次请求，请保持本页并恢复存储后重试。";
    return false;
  }
}
onMounted(() =>
  restoreRequest().catch(e => {
    storageError.value = message(e);
  })
);
const edits = ref<(UrgencySelection & { order: UrgencyOrder })[]>([]);
const searching = computed(() => props.query.trim().length >= 2);
let generation = 0;
let controller: AbortController | undefined;
let timer: ReturnType<typeof setTimeout> | undefined;

function message(e: any) {
  return e?.response?.data?.detail || e?.message || "读取失败，请重试";
}
async function load() {
  clearTimeout(timer);
  controller?.abort();
  controller = new AbortController();
  const ticket = ++generation;
  loading.value = true;
  error.value = "";
  selected.value = [];
  try {
    if (searching.value) {
      const got = await searchUrgencyOrders(
        props.query.trim(),
        offset.value,
        controller.signal
      );
      if (ticket !== generation) return;
      rows.value = got.rows;
      more.value = got.has_more;
    } else {
      const got = await listPoUrgencies(
        !history.value,
        offset.value,
        controller.signal
      );
      if (ticket !== generation) return;
      flags.value = got.rows.slice(0, 50);
      more.value = got.rows.length > 50;
    }
  } catch (e) {
    if (ticket === generation) error.value = message(e);
  } finally {
    if (ticket === generation) loading.value = false;
  }
}
watch(
  () => props.query,
  () => {
    ++generation;
    controller?.abort();
    clearTimeout(timer);
    offset.value = 0;
    selected.value = [];
    loading.value = true;
    if (!saving.value) drawer.value = false;
    timer = setTimeout(load, 300);
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  ++generation;
  clearTimeout(timer);
  controller?.abort();
});

function edit(orders: UrgencyOrder[]) {
  if (loading.value || error.value || !orders.length) return;
  edits.value = orders.map(order => ({
    order,
    order_sn: order.order_sn,
    whole_order: order.urgency?.whole_order ?? true,
    skus: order.urgency?.items.map(item => item.sku) ?? []
  }));
  reason.value = orders.length === 1 ? orders[0].urgency?.reason || "" : "";
  assigneeId.value = null;
  formError.value = "";
  drawer.value = true;
}
async function save(retry = false) {
  if (saving.value) return;
  try {
    await restoreRequest();
  } catch (e) {
    formError.value = message(e);
    return;
  }
  if (storageError.value || (requestPending.value && !retry)) return;
  if (retry) return submitPending();
  if (!reason.value.trim()) {
    formError.value = "请填写加急原因";
    return;
  }
  if (edits.value.some(e => !e.whole_order && !e.skus.length)) {
    formError.value = "每张采购单请选择至少一个 SKU，或勾选整单加急";
    return;
  }
  const request = {
    orders: edits.value.map(({ order_sn, whole_order, skus }) => ({
      order_sn,
      whole_order,
      skus
    })),
    reason: reason.value.trim(),
    assignee_id: assigneeId.value,
    request_id: createRequestId()
  };
  if (!rememberRequest(request)) return;
  await submitPending();
}
async function submitPending() {
  if (!requestPending.value) return;
  const request = requestPending.value;
  saving.value = true;
  formError.value = "";
  try {
    const got = await markPoUrgency(
      request.orders,
      request.reason,
      request.assignee_id,
      request.request_id
    );
    if (!rememberRequest(null)) return;
    retryable.value = false;
    drawer.value = false;
    feedback.value = got.notification_failed
      ? "加急已保存，但通知创建失败，请另行联系负责人。"
      : got.replayed
        ? "原请求已保存；列表已重新读取当前分工。"
        : got.notification_count
          ? "加急已保存，已给指定负责人创建站内通知；飞书结果请在分工中查看。"
          : got.created
            ? request.assignee_id
              ? "加急已保存，由本人跟进，请在分工中确认接手。"
              : "加急已保存，负责人待安排，本次不群发。"
            : "加急原因或范围已更新，原负责人保留；转交请打开分工。";
    emit("changed");
    await load();
  } catch (e) {
    const status = (e as any)?.response?.status;
    if (status && status < 500) rememberRequest(null);
    formError.value =
      message(e) +
      (requestPending.value ? "。原请求已保留，请先核对上次结果。" : "");
  } finally {
    saving.value = false;
  }
}
async function checkPending() {
  if (saving.value || !requestPending.value) return;
  saving.value = true;
  try {
    const got = await getUrgencyRequest(requestPending.value.request_id);
    if (got.found) {
      if (!rememberRequest(null)) return;
      retryable.value = false;
      drawer.value = false;
      feedback.value = "原请求已保存；下面重新读取当前分工。";
      emit("changed");
      await load();
    } else {
      retryable.value = true;
      feedback.value = "暂未查到已保存回执，可按原内容重试。请勿另外再建一笔。";
    }
  } catch (e) {
    feedback.value = "核对失败：" + message(e) + "。原请求继续保留。";
  } finally {
    saving.value = false;
  }
}
function openWork(id: number) {
  workId.value = id;
  workDialog.value = true;
}
const assignmentText = (flag: PoUrgency) =>
  !flag.assignment?.assignee_id
    ? "负责人待安排"
    : `${flag.assignment.assignee_name} · ${flag.assignment.accepted_at ? "已接手" : "待接手"}`;
async function cancel(flag: PoUrgency) {
  if (saving.value || requestPending.value || storageError.value) return;
  try {
    await ElMessageBox.confirm(
      `取消 ${flag.order_sn} 的${flag.whole_order ? "整单" : "所选 SKU"}加急？历史记录会保留。`,
      "取消采购加急",
      { confirmButtonText: "取消加急", cancelButtonText: "保留加急" }
    );
  } catch {
    return;
  }
  saving.value = true;
  try {
    await cancelPoUrgency(flag.id);
    ElMessage.success("已取消加急");
    emit("changed");
    await load();
  } catch (e) {
    ElMessage.error(message(e));
  } finally {
    saving.value = false;
  }
}
function turn(delta: number) {
  offset.value = Math.max(
    0,
    offset.value + delta * (searching.value ? 20 : 50)
  );
  load();
}
const stateText = {
  active: "加急中",
  completed: "入库完成 · 已结束",
  cancelled: "已取消"
};
</script>

<template>
  <SectionCard
    :title="searching ? '采购单搜索 · 设置加急' : '采购加急'"
    subtitle="按上方 PO / SKU 搜索；未到货也可提前加急"
    class="po-urgency-panel"
  >
    <template #extra>
      <el-checkbox
        v-if="!searching"
        v-model="history"
        @change="
          offset = 0;
          load();
        "
        >含已结束记录</el-checkbox
      >
      <el-button class="studio-ghost" :loading="loading" @click="load"
        >刷新</el-button
      >
    </template>
    <NoticeBar v-if="feedback" :description="feedback" />
    <NoticeBar v-if="storageError" tone="danger" :description="storageError"
      ><template #actions
        ><el-button text @click="restoreRequest">重试读取</el-button></template
      ></NoticeBar
    >
    <NoticeBar
      v-if="requestPending"
      description="上次保存结果还未核对，原内容已保留。"
      ><template #actions
        ><el-button text :loading="saving" @click="checkPending"
          >核对上次结果</el-button
        ><el-button v-if="retryable" text :disabled="saving" @click="save(true)"
          >按原内容重试</el-button
        ></template
      ></NoticeBar
    >
    <NoticeBar v-if="error" tone="danger" :description="error">
      <template #actions
        ><el-button text @click="load">重试</el-button></template
      >
    </NoticeBar>
    <div
      v-loading="loading"
      :inert="
        loading || !!error || saving || !!requestPending || !!storageError
      "
      class="po-results"
    >
      <template v-if="searching">
        <div class="po-toolbar">
          <span>{{
            selected.length
              ? `已选 ${selected.length} 张 PO`
              : "先选择目标 PO，再确定整单或指定 SKU"
          }}</span>
          <el-button
            class="studio-primary"
            :disabled="!selected.length || selected.length > 20"
            @click="edit(selected)"
          >
            设置加急
          </el-button>
        </div>
        <el-table
          :data="rows"
          class="studio-table"
          row-key="order_sn"
          @selection-change="selected = $event"
        >
          <el-table-column type="selection" width="44" />
          <el-table-column label="采购单" min-width="175">
            <template #default="{ row }">
              <strong>{{ row.order_sn }}</strong>
              <div class="po-muted">
                {{ row.create_time?.slice(0, 10) || "日期未提供" }}
              </div>
            </template>
          </el-table-column>
          <el-table-column
            prop="supplier_name"
            label="供应商"
            min-width="150"
          />
          <el-table-column label="采购明细" min-width="240">
            <template #default="{ row }">
              <div v-for="item in row.items" :key="item.sku" class="po-line">
                {{ item.sku }} · 采购
                {{ item.quantity_known ? item.quantity : "待核" }} · 已收
                {{ item.received }} · 已入 {{ item.inbound }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="状态 / 加急范围" min-width="190">
            <template #default="{ row }">
              <div>{{ row.status_text || "采购状态未提供" }}</div>
              <StatusBadge v-if="row.urgency" tone="warning">
                {{ row.urgency.whole_order ? "整单加急" : "指定 SKU 加急" }}
              </StatusBadge>
              <div v-if="row.urgency" class="po-muted">
                {{ assignmentText(row.urgency) }}
              </div>
              <div
                v-if="row.urgency && !row.urgency.whole_order"
                class="po-muted"
              >
                {{ row.urgency.items.map((i: any) => i.sku).join("、") }}
              </div>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="155">
            <template #default="{ row }">
              <el-button text @click="edit([row])">{{
                row.urgency ? "修改加急" : "加急"
              }}</el-button>
              <el-button v-if="row.urgency" text @click="cancel(row.urgency)"
                >取消</el-button
              >
              <el-button
                v-if="row.urgency"
                text
                @click="openWork(row.urgency.id)"
                >分工／进度</el-button
              >
            </template>
          </el-table-column>
          <template #empty>
            <EmptyState
              title="没有匹配的采购单"
              description="可换完整 PO 单号或采购 SKU 重试；下方仍可查看包裹追溯结果。"
            />
          </template>
        </el-table>
      </template>
      <template v-else>
        <EmptyState
          v-if="!flags.length && !loading && !error"
          title="暂无加急记录"
          description="在上方输入 PO 单号或 SKU，选择采购单后设置加急。"
        />
        <div v-for="flag in flags" :key="flag.id" class="po-flag">
          <div class="po-toolbar">
            <strong
              >{{ flag.order_sn }} ·
              {{ flag.whole_order ? "整单" : "指定 SKU" }}</strong
            >
            <StatusBadge
              :tone="
                flag.status === 'active'
                  ? 'warning'
                  : flag.status === 'completed'
                    ? 'success'
                    : 'neutral'
              "
            >
              {{ stateText[flag.status] }}
            </StatusBadge>
            <el-button
              v-if="flag.status === 'active'"
              text
              @click="cancel(flag)"
              >取消加急</el-button
            >
          </div>
          <p>{{ flag.reason }}</p>
          <div class="po-toolbar">
            <span>{{ assignmentText(flag) }}</span
            ><el-button text @click="openWork(flag.id)"
              >查看分工／进度</el-button
            >
          </div>
          <div v-for="item in flag.items" :key="item.sku" class="po-line">
            {{ item.sku }} · 已入库 {{ item.inbound }} / {{ item.quantity }}
            <span v-if="item.remaining"> · 还差 {{ item.remaining }}</span>
          </div>
          <p class="po-muted">
            {{ flag.marked_by_name }} ·
            {{ flag.marked_at?.replace("T", " ").slice(0, 16) }}
            <span v-if="flag.cancelled_by_name">
              · {{ flag.cancelled_by_name }} 取消</span
            >
          </p>
        </div>
      </template>
    </div>
    <div v-if="offset || more" class="po-toolbar po-pagination">
      <el-button
        class="studio-ghost"
        :disabled="loading || !offset"
        @click="turn(-1)"
        >上一页</el-button
      >
      <el-button
        class="studio-ghost"
        :disabled="loading || !more"
        @click="turn(1)"
        >下一页</el-button
      >
    </div>
  </SectionCard>
  <el-drawer
    v-model="drawer"
    title="设置采购加急"
    class="studio-drawer"
    size="min(640px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!saving"
    :close-on-press-escape="!saving"
    :show-close="!saving"
  >
    <NoticeBar
      v-if="requestPending"
      description="上次保存结果尚未核对，原内容已保留。"
      ><template #actions
        ><el-button text :loading="saving" @click="checkPending"
          >核对上次结果</el-button
        ><el-button v-if="retryable" text :disabled="saving" @click="save(true)"
          >按原内容重试</el-button
        ></template
      ></NoticeBar
    >
    <NoticeBar v-if="formError" tone="danger" :description="formError" />
    <div class="po-form" :inert="saving || !!requestPending || !!storageError">
      <p class="po-muted">
        分批到货继承加急，所选范围全部入库后自动结束。加急仅在本网站生效。
      </p>
      <section v-for="editRow in edits" :key="editRow.order_sn" class="po-flag">
        <strong
          >{{ editRow.order_sn }} · {{ editRow.order.supplier_name }}</strong
        >
        <el-checkbox v-model="editRow.whole_order">整单加急</el-checkbox>
        <el-checkbox-group
          v-model="editRow.skus"
          :disabled="editRow.whole_order"
          class="po-skus"
        >
          <el-checkbox
            v-for="item in editRow.order.items"
            :key="item.sku"
            :value="item.sku"
          >
            {{ item.sku }} · {{ item.product_name }}（采购
            {{ item.quantity_known ? item.quantity : "待核" }}）
          </el-checkbox>
        </el-checkbox-group>
      </section>
      <el-form label-position="top">
        <el-form-item
          label="加急原因"
          required
          :error="!reason.trim() ? formError : ''"
        >
          <el-input
            v-model="reason"
            type="textarea"
            :rows="3"
            maxlength="500"
            show-word-limit
            placeholder="说明为什么需要优先处理"
          />
        </el-form-item>
        <el-form-item
          v-if="edits.some(row => !row.order.urgency)"
          label="新加急负责人（选填）"
        >
          <UrgencyAssigneeSelect
            v-model="assigneeId"
            :disabled="saving || !!requestPending"
          />
        </el-form-item>
      </el-form>
      <p class="po-muted">
        只给新建加急安排负责人；已有加急保留原分工，转交请打开分工。
      </p>
    </div>
    <template #footer>
      <el-button class="studio-ghost" :disabled="saving" @click="drawer = false"
        >返回</el-button
      >
      <el-button
        class="studio-primary"
        :loading="saving"
        :disabled="!!requestPending || !!storageError"
        @click="save(false)"
        >保存加急</el-button
      >
    </template>
  </el-drawer>
  <el-dialog
    v-model="workDialog"
    title="加急跟进"
    width="min(720px, calc(100vw - 24px))"
    class="studio-dialog"
    destroy-on-close
    @closed="load"
  >
    <iframe
      v-if="workId"
      class="po-work-frame"
      title="当前加急的负责人和接手记录"
      :src="`/purchase-warehouse-app/urgency-work.html?kind=po&id=${workId}&embedded=1`"
    />
  </el-dialog>
</template>

<style scoped>
.po-urgency-panel {
  margin: 16px 0;
}

.po-work-frame {
  width: 100%;
  height: min(680px, 72dvh);
  border: 0;
}

.po-results {
  min-height: 80px;
}

.po-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
  padding: 8px 0;
}

.po-toolbar > :first-child {
  margin-right: auto;
}

.po-muted {
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-muted);
}

.po-flag {
  padding: 16px 0;
  border-bottom: 1px solid var(--line);
}

.po-flag p {
  margin: 8px 0;
  overflow-wrap: anywhere;
}

.po-flag > strong {
  display: block;
  margin-bottom: 8px;
}

.po-line {
  padding: 4px 0;
  font-size: var(--text-reading);
  overflow-wrap: anywhere;
}

.po-form {
  font-size: var(--text-reading);
  color: var(--ink-body);
}

.po-skus {
  display: flex;
  flex-direction: column;
  line-height: 1.6;
}

.po-skus :deep(.el-checkbox) {
  height: auto;
  margin: 4px 0;
  white-space: normal;
}

.po-skus :deep(.el-checkbox__label) {
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.po-pagination {
  justify-content: flex-end;
}

.po-results :deep(.el-table__empty-text) {
  width: 100%;
  line-height: normal;
}
</style>
