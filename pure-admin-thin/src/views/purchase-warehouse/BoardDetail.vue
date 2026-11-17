<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from "vue";
import { useRouter } from "vue-router";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import { getBoardDetail, type BoardDetail } from "@/api/warehouse-locations";
import { boardStatus } from "./board-status";

const props = defineProps<{ boardId: number | null; boardNo: string }>();
const emit = defineEmits<{ close: [] }>();
const router = useRouter();
const detail = ref<BoardDetail | null>(null);
const loading = ref(false);
const error = ref("");
let request = 0;

async function load() {
  const id = props.boardId;
  const current = ++request;
  detail.value = null;
  error.value = "";
  loading.value = id !== null;
  if (id === null) return;
  try {
    const result = await getBoardDetail(id);
    if (current === request) detail.value = result;
  } catch (e: any) {
    if (current === request)
      error.value = e?.response?.data?.detail || e?.message || "请稍后重试";
  } finally {
    if (current === request) loading.value = false;
  }
}

watch(() => props.boardId, load, { immediate: true });
onBeforeUnmount(() => request++);

function collect() {
  if (!detail.value) return;
  const board = detail.value.board.board_no;
  emit("close");
  router.push({ name: "WarehouseQcBoard", query: { board } });
}

function time(value?: string | null) {
  return value ? value.replace("T", " ").slice(0, 16) : "未记录";
}
</script>

<template>
  <el-drawer
    :model-value="boardId !== null"
    :title="`周转板 ${boardNo}`"
    class="studio-drawer board-detail"
    size="min(720px, calc(100vw - 24px))"
    @update:model-value="!$event && emit('close')"
  >
    <div v-if="loading" role="status" class="board-note">正在加载板内明细…</div>
    <EmptyState
      v-else-if="error"
      title="板内明细获取失败"
      :description="`${error}。当前不能判断板上是否有货。`"
    >
      <el-button class="studio-ghost" @click="load">重试</el-button>
    </EmptyState>
    <template v-else-if="detail">
      <div class="board-summary">
        <StatusBadge
          :tone="boardStatus(detail.board.status, detail.units.length).tone"
        >
          {{ boardStatus(detail.board.status, detail.units.length).label }}
        </StatusBadge>
        <span>当前 {{ detail.units.length }} 条质检记录</span>
        <el-button class="studio-ghost" @click="load">刷新明细</el-button>
      </div>
      <p class="board-note">
        仅显示当前这一轮关联的货物；质检记录条数不是商品件数。全部入库后周转板自动腾空。
      </p>
      <FactList v-if="detail.board.closed_at">
        <FactItem label="封板人">
          {{ detail.board.closed_by_name || "未记录" }}
        </FactItem>
        <FactItem label="封板时间">{{ time(detail.board.closed_at) }}</FactItem>
      </FactList>
      <EmptyState
        v-if="!detail.units.length"
        size="compact"
        title="当前没有关联货物"
        :description="
          detail.board.status === '装载中'
            ? '这块板可继续使用，在「收板」页添加质检完成的货物。'
            : '板内明细为空，请结合当前流程状态核对现场情况。'
        "
      />
      <div v-else class="board-units">
        <article v-for="unit in detail.units" :key="unit.id" class="board-unit">
          <div class="board-unit-head">
            <strong class="board-sku">{{ unit.target_sku }}</strong>
            <StatusBadge>{{ unit.status }}</StatusBadge>
          </div>
          <p class="board-product">
            {{ unit.target_product_name || "未记录品名" }}
          </p>
          <FactList>
            <FactItem label="采购计划">{{ unit.plan_sn || "未记录" }}</FactItem>
            <FactItem v-if="unit.ptp_sn" label="加工计划">{{
              unit.ptp_sn
            }}</FactItem>
            <FactItem label="采购应到">
              {{
                unit.sets_expected == null
                  ? "暂未获取"
                  : `${unit.sets_expected} ${unit.kind === "combo" ? "套" : "件"}`
              }}
            </FactItem>
            <FactItem label="质检开工人">
              {{ unit.qc_started_by_name || "未记录" }}
            </FactItem>
            <FactItem label="提交人">
              {{ unit.submitted_by_name || "未记录" }}
            </FactItem>
            <FactItem label="上板人">{{
              unit.board_loaded_by_name || "未记录"
            }}</FactItem>
            <FactItem label="上板时间">{{
              time(unit.board_loaded_at)
            }}</FactItem>
          </FactList>
        </article>
      </div>
    </template>
    <template #footer>
      <p v-if="!router.hasRoute('WarehouseQcBoard')" class="board-note">
        查看明细只需云仓管理权限；上板、下板和封板需质检权限，请联系质检员处理。
      </p>
      <div class="board-actions">
        <el-button class="studio-ghost" @click="emit('close')">关闭</el-button>
        <el-button
          v-if="router.hasRoute('WarehouseQcBoard')"
          class="studio-primary"
          :disabled="loading || !detail"
          @click="collect"
        >
          前往收板
        </el-button>
      </div>
    </template>
  </el-drawer>
</template>

<style scoped>
.board-summary,
.board-unit-head,
.board-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}

.board-summary,
.board-product,
.board-note {
  font-size: var(--text-reading);
  line-height: 1.6;
  color: var(--ink-body);
}

.board-note {
  margin: 12px 0;
  color: var(--ink-muted);
}

.board-unit {
  padding: 20px 0;
  border-top: 1px solid var(--line);
}

.board-units {
  margin-top: 16px;
}

.board-sku {
  min-width: 0;
  font-family: var(--font-mono);
  font-size: var(--text-reading);
  color: var(--ink-strong);
  overflow-wrap: anywhere;
}

.board-product {
  margin: 8px 0 16px;
  overflow-wrap: anywhere;
}

.board-actions {
  justify-content: flex-end;
}
</style>
