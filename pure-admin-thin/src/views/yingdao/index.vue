<script setup lang="ts">
/**
 * 重新生成发货单 —— 发货单没建成时的补救动作。
 *
 * 与雅典娜机器人菜单是同一件事的第二个入口,后端 `/api/yingdao` 共用一套
 * 查单 / 门禁 / 阶段 / 触发逻辑,这里只做壳。
 *
 * 🔴 **人工补跑不按审批编号去重**(用户已拍板)。
 *    「确认」按钮点下去立刻 disabled + loading、确认框在跑的时候不许关,
 *    防止机械性双击 —— 别为了"顺手"把这几处放开。
 *
 * 🔴 **结果话术不许合并**(能做 / 确定没做成 / 判不了 / 已排队):
 *    ok       → 影刀已接单。
 *    rejected → 确定没跑起来,可以放心再试。
 *    unknown  → 请求发出去了但结果不明,**不引导重试**,让人去领星确认。
 *    queued   → 只确认任务已排队,文件已提交也不等于影刀执行成功。
 *    网络超时 / 5xx 也归 unknown —— 请求已经出去了,我们不知道后端跑到哪。
 *    只有 4xx 才是 rejected:那几道闸(格式 / 权限 / 不存在 / 阶段不对)
 *    全在 `_load_and_gate` 里,影刀那一步根本没走到。
 */
import { computed, onMounted, ref } from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import {
  getShippingOrder,
  getShippingOrderFileTask,
  listShippingOrders,
  triggerShippingOrder,
  type ShippingOrderDetail,
  type ShippingOrderRow
} from "@/api/yingdao";

defineOptions({ name: "YingdaoShippingOrder" });

/** 不带关键词时后端只回这么多天;带关键词时后端忽略它、跨全部时间搜。 */
const DAYS = 7;

const rows = ref<ShippingOrderRow[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const loading = ref(false);
const loadError = ref("");

const qDraft = ref("");
const q = ref("");

/** 每行一条就地结论,key 是审批编号。翻页不清,回来还看得见上次拉的结果。 */
type NoteTone = "success" | "danger" | "warning";
const notes = ref<
  Record<string, { tone: NoteTone; text: string; taskId?: string }>
>({});
const checkingTasks = ref<Record<string, boolean>>({});

const dialogOpen = ref(false);
const detail = ref<ShippingOrderDetail | null>(null);
/** 正在为哪一行取最新事实(确认框还没弹出来的那一小段) */
const opening = ref("");
/** 触发请求在飞。全局唯一,确认框是模态的,同时只可能有一条。 */
const triggering = ref(false);
const fileMode = computed(() => detail.value?.trigger_mode === "file");
const confirmHint = computed(() => {
  if (triggering.value) {
    return fileMode.value
      ? "正在提交文件触发任务。请等待回执，别关闭页面或再次提交。"
      : "正在拉影刀,最长可能要等一分多钟。别关页面,也别再点一次 —— 后端不会帮你去重。";
  }
  return fileMode.value
    ? "会提交文件触发任务，由 Windows 生成触发文件后运行「领星-发货单」。任务排队或文件提交都不代表业务执行成功。"
    : "会去影刀重新跑一次「领星-发货单」。结果会发到数字化部群里。";
});

function errMsg(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.message || fallback;
}

function setNote(
  serial: string,
  tone: NoteTone,
  text: string,
  taskId?: string
) {
  notes.value = { ...notes.value, [serial]: { tone, text, taskId } };
}

async function checkFileTask(serial: string) {
  const taskId = notes.value[serial]?.taskId;
  if (!taskId || checkingTasks.value[serial]) return;
  checkingTasks.value = { ...checkingTasks.value, [serial]: true };
  try {
    const task = await getShippingOrderFileTask(taskId);
    // 人工补跑可能已产生另一条任务，旧查询不能覆盖新回执。
    if (notes.value[serial]?.taskId !== taskId) return;
    const statusText = {
      queued: "任务已排队，等待 Windows 领取。",
      leased: "Windows 已领取，等待提交触发文件。",
      emitted: "触发文件已提交，影刀业务是否执行成功还需到领星确认。",
      uncertain: "文件提交结果待核实，请检查 Windows 和领星，别直接重试。"
    }[task.status];
    setNote(
      serial,
      task.status === "emitted" ? "success" : "warning",
      `${statusText}任务编号：${taskId}${task.error ? `；${task.error}` : ""}`,
      taskId
    );
  } catch (e: any) {
    if (notes.value[serial]?.taskId !== taskId) return;
    setNote(
      serial,
      "warning",
      `未能查询文件状态：${errMsg(e, "请求没拿到回应")}。任务编号：${taskId}；可再次查看状态，别重新触发。`,
      taskId
    );
  } finally {
    checkingTasks.value = { ...checkingTasks.value, [serial]: false };
  }
}

async function load() {
  loading.value = true;
  loadError.value = "";
  try {
    const res = await listShippingOrders({
      q: q.value,
      days: DAYS,
      page: page.value,
      page_size: pageSize.value
    });
    rows.value = res?.items ?? [];
    total.value = res?.total ?? 0;
  } catch (e: any) {
    rows.value = [];
    total.value = 0;
    loadError.value = errMsg(e, "加载失败");
  } finally {
    loading.value = false;
  }
}

onMounted(load);

function applySearch() {
  q.value = qDraft.value.trim();
  page.value = 1;
  load();
}

function clearSearch() {
  qDraft.value = "";
  applySearch();
}

function onPageChange(p: number) {
  page.value = p;
  load();
}

function onSizeChange(s: number) {
  pageSize.value = s;
  page.value = 1;
  load();
}

/* ── 状态 ──────────────────────────────────────────────────────────────
   后端回的是大写英文枚举(PENDING / APPROVED / REJECTED / CANCELED),
   直接摆出来没人看得懂,翻成中文;认不出的原样透出,不假装知道。 */
const STATUS_LABELS: Record<string, string> = {
  PENDING: "审批中",
  APPROVED: "已通过",
  REJECTED: "已拒绝",
  CANCELED: "已作废"
};

function statusLabel(s: string) {
  return STATUS_LABELS[s] || s || "—";
}

function statusTone(s: string) {
  if (s === "APPROVED") return "success";
  if (s === "REJECTED") return "danger";
  if (s === "PENDING") return "ink";
  return "default";
}

const searching = computed(() => q.value !== "");

const emptyTitle = computed(() =>
  searching.value
    ? `没有匹配「${q.value}」的发货单`
    : "近 7 天没有可重新生成的发货单"
);

const emptyDesc = computed(() =>
  searching.value
    ? "换个关键词试试 —— 编号 / 店铺 / 发起人都能搜。看不到别人发起的单是正常的:只有数字化部能看全部。"
    : "用上面的搜索框按编号 / 店铺 / 发起人找更早的。"
);

/* ── 触发 ────────────────────────────────────────────────────────────── */

async function openConfirm(row: ShippingOrderRow) {
  if (!row.can_trigger || opening.value || triggering.value) return;
  opening.value = row.serial_number;
  try {
    // 不信任列表里的事实(可能已经放了很久),重新问一次后端
    detail.value = await getShippingOrder(row.serial_number);
    if (!detail.value.can_trigger) {
      setNote(
        row.serial_number,
        "danger",
        detail.value.refuse_reason || "这张单当前不允许触发"
      );
      return;
    }
    dialogOpen.value = true;
  } catch (e: any) {
    // 这一步只查不写,失败就是「这单现在不能拉」,影刀没被碰过
    setNote(row.serial_number, "danger", errMsg(e, "拿不到这张单的最新状态"));
  } finally {
    opening.value = "";
  }
}

async function confirmTrigger() {
  if (!detail.value || triggering.value) return; // 防双击第一道闸
  const serial = detail.value.serial_number;
  triggering.value = true;
  try {
    const res = await triggerShippingOrder(serial);
    if (res.outcome === "queued" && res.task_id) {
      setNote(
        serial,
        "warning",
        `任务已排队，等待 Windows 提交触发文件。任务编号：${res.task_id}；可查看文件状态，业务结果请到领星确认。`,
        res.task_id
      );
    } else if (res.outcome === "ok") {
      setNote(
        serial,
        "success",
        `已拉起影刀,jobUuid=${res.job_uuid || "-"}${res.notified ? "" : "(群通知没发出去)"}`
      );
    } else if (res.outcome === "rejected") {
      setNote(
        serial,
        "danger",
        `没拉起来:${res.error || "影刀拒绝了这次请求"}。确定没跑,可以再试一次。`
      );
    } else {
      setNote(
        serial,
        "warning",
        `结果未知,请到领星确认发货单建成了没有,别直接重试。${res.error ? `(${res.error})` : ""}`
      );
    }
  } catch (e: any) {
    const status = e?.response?.status;
    if (typeof status === "number" && status >= 400 && status < 500) {
      setNote(serial, "danger", `${errMsg(e, "触发失败")}(影刀没被触发)`);
    } else {
      setNote(
        serial,
        "warning",
        `结果未知(${errMsg(e, "请求没拿到回应")}),请到领星确认发货单建成了没有,别直接重试。`
      );
    }
  } finally {
    triggering.value = false;
    dialogOpen.value = false;
  }
}
</script>

<template>
  <div class="yd-page">
    <PageHeader
      title="重新生成发货单"
      subtitle="发货单没建成时,在这里重新拉起影刀"
    >
      <button
        class="yd-btn ghost"
        type="button"
        :disabled="loading || triggering"
        @click="load"
      >
        <IconifyIconOffline icon="ri/refresh-line" />
        刷新
      </button>
    </PageHeader>

    <section v-loading="loading" class="yd-panel">
      <div class="yd-filters">
        <input
          v-model="qDraft"
          class="yd-input"
          type="text"
          placeholder="搜索 审批编号 / 发货店铺 / 发起人"
          @keyup.enter="applySearch"
        />
        <button class="yd-btn" type="button" @click="applySearch">搜索</button>
        <button
          v-if="searching"
          class="yd-btn ghost"
          type="button"
          @click="clearSearch"
        >
          清除
        </button>
        <span class="yd-grow" />
        <span class="yd-scope">{{
          searching ? "已跨全部时间搜索" : "默认只看近 7 天"
        }}</span>
        <span class="yd-count mono">{{ total }}</span>
      </div>

      <p v-if="loadError" class="yd-loaderr">{{ loadError }}</p>

      <EmptyState
        v-else-if="!loading && !rows.length"
        class="yd-empty"
        icon="ri/truck-line"
        :title="emptyTitle"
        :description="emptyDesc"
      />

      <div v-else class="yd-list">
        <div class="yd-row yd-head">
          <span class="c-serial">审批编号</span>
          <span class="c-store">发货店铺</span>
          <span class="c-user">发起人</span>
          <span class="c-node">当前节点</span>
          <span class="c-status">状态</span>
          <span class="c-act">操作</span>
        </div>

        <div v-for="row in rows" :key="row.serial_number" class="yd-item">
          <div class="yd-row">
            <span class="c-serial mono" data-label="审批编号">{{
              row.serial_number
            }}</span>
            <span class="c-store" data-label="发货店铺">{{
              row.delivery_store || "—"
            }}</span>
            <span class="c-user" data-label="发起人">{{
              row.initiator || "—"
            }}</span>
            <span class="c-node" data-label="当前节点">{{
              row.current_node || "—"
            }}</span>
            <span class="c-status" data-label="状态">
              <span class="yd-chip" :data-tone="statusTone(row.status)">{{
                statusLabel(row.status)
              }}</span>
            </span>
            <span class="c-act">
              <button
                class="yd-btn act"
                type="button"
                :disabled="!row.can_trigger || triggering || !!opening"
                :title="row.can_trigger ? '重新生成发货单' : row.refuse_reason"
                @click="openConfirm(row)"
              >
                {{ opening === row.serial_number ? "读取中…" : "重新生成" }}
              </button>
            </span>
          </div>

          <!-- 拉不动的原因 / 上一次的结论。都长在行下面,不藏进 hover -->
          <p
            v-if="notes[row.serial_number]"
            class="yd-note"
            :data-tone="notes[row.serial_number].tone"
          >
            {{ notes[row.serial_number].text }}
            <button
              v-if="notes[row.serial_number].taskId"
              class="yd-btn ghost yd-task-check"
              type="button"
              :disabled="!!checkingTasks[row.serial_number] || triggering"
              @click="checkFileTask(row.serial_number)"
            >
              {{
                checkingTasks[row.serial_number] ? "查询中…" : "查看文件状态"
              }}
            </button>
          </p>
          <p v-else-if="!row.can_trigger && row.refuse_reason" class="yd-note">
            {{ row.refuse_reason }}
          </p>
        </div>
      </div>

      <div v-if="total > pageSize" class="yd-pager">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :total="total"
          :page-sizes="[20, 50, 100]"
          :disabled="triggering"
          layout="prev, pager, next, sizes"
          small
          @current-change="onPageChange"
          @size-change="onSizeChange"
        />
      </div>
    </section>

    <!-- 确认框:跑起来之后不许关(关掉 = 用户以为没发生,回头再点一次) -->
    <el-dialog
      v-model="dialogOpen"
      title="确认重新生成发货单"
      :width="520"
      :close-on-click-modal="!triggering"
      :close-on-press-escape="!triggering"
      :show-close="!triggering"
    >
      <div v-if="detail" class="yd-confirm">
        <div class="cf-row">
          <span class="cf-k">审批编号</span>
          <span class="cf-v mono">{{ detail.serial_number }}</span>
        </div>
        <div class="cf-row">
          <span class="cf-k">发货店铺</span>
          <span class="cf-v">{{ detail.delivery_store || "—" }}</span>
        </div>
        <div class="cf-row">
          <span class="cf-k">发起人</span>
          <span class="cf-v">{{ detail.initiator || "—" }}</span>
        </div>
        <div class="cf-row">
          <span class="cf-k">当前节点</span>
          <span class="cf-v">{{ detail.current_node || "—" }}</span>
        </div>
        <div class="cf-row">
          <span class="cf-k">状态</span>
          <span class="cf-v">
            <span class="yd-chip" :data-tone="statusTone(detail.status)">{{
              statusLabel(detail.status)
            }}</span>
          </span>
        </div>
        <a
          v-if="detail.approval_links?.pc"
          class="cf-link"
          :href="detail.approval_links.pc"
          target="_blank"
          rel="noopener noreferrer"
        >
          查看审批
          <IconifyIconOffline icon="ph/arrow-square-out" />
        </a>
        <p class="cf-hint">
          {{ confirmHint }}
        </p>
      </div>

      <template #footer>
        <button
          class="yd-btn ghost"
          type="button"
          :disabled="triggering"
          @click="dialogOpen = false"
        >
          取消
        </button>
        <button
          class="yd-btn primary"
          type="button"
          :disabled="triggering"
          @click="confirmTrigger"
        >
          {{ triggering ? "提交中…" : "确认重新生成" }}
        </button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
/* 圆角按用户偏好走 Apple HIG 大圆角(主承载面 16 / 卡片 12 / 控件 8),不用 2-4-8 的小 token */
.yd-page {
  min-height: 100%;
  padding: 8px 12px 16px;
}

.mono {
  font-family: var(--font-mono);
}

.yd-btn {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  min-height: 32px;
  padding: 6px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
  color: var(--ink-body);
  font-size: 13.5px;
  white-space: nowrap;
  cursor: pointer;

  &:hover:not(:disabled) {
    color: var(--brand-600);
    border-color: color-mix(in srgb, var(--brand-600) 44%, var(--line));
  }

  &:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  &.ghost {
    background: transparent;
  }

  /* 每个操作区只有一个 primary(STYLE.md §5.1)—— 就是确认框里那一个 */
  &.primary {
    border-color: var(--brand-600);
    background: var(--brand-600);
    color: #fff;

    &:hover:not(:disabled) {
      color: #fff;
      border-color: var(--brand-600);
      opacity: 0.9;
    }
  }
}

.yd-panel {
  overflow: hidden;
  border: 1px solid var(--line);

  /* Apple HIG 风格圆角。这是本页唯一的主承载面,对齐 ops-toolbox 的 .otb-body(16) */
  border-radius: 16px;
  background: var(--surface-panel);
}

.yd-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  padding: 12px;
  border-bottom: 1px solid var(--line);
}

.yd-input {
  flex: 1 1 240px;
  min-width: 0;
  max-width: 320px;
  min-height: 32px;
  padding: 6px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  outline: none;
  background: var(--surface-panel);
  color: var(--ink-strong);
  font-size: 14px;

  &:focus {
    border-color: color-mix(in srgb, var(--brand-600) 58%, var(--line));
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-600) 10%, transparent);
  }
}

.yd-grow {
  flex: 1;
}

.yd-scope {
  color: var(--ink-muted);
  font-size: 13px;
}

.yd-count {
  color: var(--ink-muted);
  font-size: 13px;
}

.yd-loaderr {
  margin: 0;
  padding: 24px 14px;
  color: var(--danger);
  font-size: 14px;
  text-align: center;
}

/* 空态用共享组件,但它自己带承载面 —— 套在 panel 里要把那层壳去掉。
   两段选择器是为了压过 EmptyState 自己的 `.portal-empty`(同为一个类,平手会看顺序) */
.yd-panel .yd-empty {
  border: 0;
  border-radius: 0;
  background: transparent;
}

.yd-list {
  display: flex;
  flex-direction: column;
}

.yd-item {
  border-bottom: 1px solid var(--line);

  &:last-child {
    border-bottom: 0;
  }

  &:hover {
    background: var(--surface-sunken);
  }
}

.yd-row {
  display: grid;
  grid-template-columns:
    148px minmax(140px, 1.4fr) 96px minmax(120px, 1fr)
    92px 132px;
  gap: 12px;
  align-items: center;
  min-height: 46px;
  padding: 8px 12px;
  color: var(--ink-body);
  font-size: 13.5px;

  > span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  &.yd-head {
    border-bottom: 1px solid var(--line);
    background: var(--surface-panel);
    color: var(--ink-muted);
    font-size: 13px;
  }
}

.yd-row > .c-serial {
  color: var(--ink-strong);
}

/* 徽章和按钮不能被上面那条 ellipsis 规则裁掉,选择器要压得过 `.yd-row > span` */
.yd-row > .c-status,
.yd-row > .c-act {
  overflow: visible;
}

.yd-row > .c-act {
  display: flex;
  flex-direction: column;
  gap: 6px;
  align-items: stretch;
}

.c-act .yd-btn {
  width: 100%;
  justify-content: center;
  padding: 6px 8px;
}

.yd-chip {
  display: inline-flex;
  align-items: center;
  min-height: 22px;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
  color: var(--ink-muted);
  font-size: 13px;
  line-height: 1.25;

  &[data-tone="ink"] {
    background: var(--surface-sunken);
    color: var(--ink-strong);
  }

  &[data-tone="success"] {
    border-color: color-mix(in srgb, var(--success) 36%, var(--line));
    background: color-mix(in srgb, var(--success) 7%, transparent);
    color: var(--success);
  }

  &[data-tone="danger"] {
    border-color: color-mix(in srgb, var(--danger) 42%, var(--line));
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    color: var(--danger);
  }
}

/* 行下的一句话:拉不动的原因,或上一次触发的结论。三态各自一种语义色 */
.yd-note {
  margin: 0 12px 10px;
  padding: 8px 10px;
  border-radius: 8px;
  /* 默认(拉不动的原因)不上底色 —— 行 hover 也是 surface-sunken,会糊成一片 */
  box-shadow: inset 2px 0 0 var(--line-strong);
  color: var(--ink-muted);
  font-size: 13.5px;
  line-height: 1.5;
  overflow-wrap: anywhere;

  &[data-tone="success"] {
    box-shadow: inset 2px 0 0 var(--success);
    background: color-mix(in srgb, var(--success) 8%, transparent);
    color: var(--ink-body);
  }

  &[data-tone="danger"] {
    box-shadow: inset 2px 0 0 var(--danger);
    background: color-mix(in srgb, var(--danger) 8%, transparent);
    color: var(--ink-body);
  }

  &[data-tone="warning"] {
    box-shadow: inset 2px 0 0 var(--warning);
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--ink-body);
  }
}

.yd-task-check {
  margin-left: 8px;
}

.yd-task-check:hover:not(:disabled) {
  border-color: var(--line);
  background: var(--surface-sunken);
  color: var(--ink-strong);
}

.yd-pager {
  display: flex;
  justify-content: flex-end;
  padding: 10px 12px;
  border-top: 1px solid var(--line);
}

/* ── 确认框 ── */
.yd-confirm {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cf-row {
  display: flex;
  gap: 12px;
  align-items: baseline;
}

.cf-k {
  flex: 0 0 72px;
  color: var(--ink-muted);
  font-size: 13.5px;
}

.cf-v {
  min-width: 0;
  color: var(--ink-strong);
  font-size: 14px;
  overflow-wrap: anywhere;
}

.cf-link {
  display: inline-flex;
  gap: 6px;
  align-items: center;
  align-self: flex-start;
  color: var(--brand-600);
  font-size: 13.5px;
  text-decoration: none;

  &:hover {
    text-decoration: underline;
  }
}

.cf-hint {
  margin: 2px 0 0;
  padding-top: 10px;
  border-top: 1px solid var(--line);
  color: var(--ink-muted);
  font-size: 13.5px;
  line-height: 1.6;
}

/* ── 窄屏:表格塌成带标签的堆叠行,不横向溢出 ── */
@media (max-width: 760px) {
  .yd-row.yd-head {
    display: none;
  }

  .yd-row {
    display: block;
    padding: 10px 12px;

    > span {
      display: flex;
      gap: 10px;
      align-items: baseline;
      overflow: visible;
      white-space: normal;
    }

    /* 列头没了,每格自己带标签。操作格不是数据、没有 data-label,别给它留空槽 */
    > span[data-label]::before {
      flex: 0 0 68px;
      content: attr(data-label);
      color: var(--ink-muted);
      font-size: 13px;
    }

    > span + span {
      margin-top: 6px;
    }

    > .c-act {
      margin-top: 10px;
    }
  }

  .yd-input {
    max-width: none;
  }
}
</style>
