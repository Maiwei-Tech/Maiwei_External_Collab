<script setup lang="ts">
import "./clearance-ui.scss";
import { moneyText } from "./money";
import { emitter } from "@/utils/mitt";
import { ref, computed, onMounted, onBeforeUnmount } from "vue";
import { onBeforeRouteLeave, onBeforeRouteUpdate } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import SectionCard from "@/components/portal/SectionCard.vue";
import PlanChoice from "./PlanChoice.vue";
import PurchasePlans from "./PurchasePlans.vue";
import {
  planTask,
  savePlanTask,
  clearanceError,
  type PlanDetail
} from "@/api/procurement-clearance";
const emit = defineEmits<{ locked: [value: boolean] }>();
const props = defineProps<{ taskId: string }>();
const current = ref<PlanDetail>();
const readonly = computed(
  () =>
    !current.value || ["submitted", "finalized"].includes(current.value.status)
);
const plans = ref<Record<string, string>>({});
const dirty = ref(false);
const busy = ref(false);
const error = ref("");
const transferred = ref(false);
function afterTransfer(rowId: string) {
  transferred.value = true;
  const target = current.value?.rows.find(r => r.rowId === rowId);
  if (!target || !current.value) return;
  const removed = current.value.rows.filter(
    r => r.SKU === target.SKU && r["仓库"] === target["仓库"]
  );
  current.value.rows = current.value.rows.filter(r => !removed.includes(r));
  removed.forEach(r => delete plans.value[r.rowId]);
  dirty.value = current.value.rows.some(
    r => plans.value[r.rowId] !== r.运营方案
  );
  if (!current.value.rows.length) current.value = undefined;
}
const page = ref(1);
const rows = computed(
  () => current.value?.rows.slice((page.value - 1) * 20, page.value * 20) ?? []
);
const filled = computed(
  () => Object.values(plans.value).filter(v => v.trim()).length
);
async function leave() {
  if (!dirty.value) return true;
  try {
    await ElMessageBox.confirm(
      "有尚未保存的运营方案，离开会丢失这些修改。",
      "离开填写页",
      { confirmButtonText: "放弃修改并离开", cancelButtonText: "继续填写" }
    );
    return true;
  } catch {
    return false;
  }
}
onBeforeRouteLeave(leave);
onBeforeRouteUpdate(leave);
function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value) {
    event.preventDefault();
    event.returnValue = "";
  }
}
onMounted(() => {
  window.addEventListener("beforeunload", beforeUnload);
  void load();
});
onBeforeUnmount(() => window.removeEventListener("beforeunload", beforeUnload));
async function load() {
  if (dirty.value && !(await leave())) return;
  busy.value = true;
  error.value = "";
  try {
    const value = await planTask(props.taskId);
    current.value = value;
    emit("locked", value.status === "finalized");
    plans.value = Object.fromEntries(
      value.rows.map(r => [r.rowId, String(r.运营方案 || "")])
    );
    dirty.value = false;
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function pullLedger() {
  if (dirty.value && !(await leave())) return;
  busy.value = true;
  try {
    await http.request(
      "post",
      `/api/procurement-clearance/plan-tasks/${props.taskId}/pull-ledger`
    );
    dirty.value = false;
    await load();
    ElMessage.success("已载入实时台账的最新方案");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
async function save(submit: boolean) {
  if (busy.value || !current.value) return false;
  if (readonly.value || (!dirty.value && !submit)) return true;
  if (submit) {
    try {
      await ElMessageBox.confirm(
        "空白明细默认延长；弃置需填写店铺，发走按所选月份月底预测费用，异常进入采购共享待办。提交后本组方案锁定，需要修改时由采购退回。",
        "提交运营方案",
        { confirmButtonText: "确认提交", cancelButtonText: "继续填写" }
      );
    } catch {
      return false;
    }
  }
  busy.value = true;
  error.value = "";
  try {
    current.value = await savePlanTask(
      props.taskId,
      current.value.version,
      plans.value,
      submit
    );
    dirty.value = false;
    emitter.emit("clearanceChanged");
    ElMessage.success(submit ? "运营方案已提交" : "草稿已保存");
    return true;
  } catch (e) {
    error.value = clearanceError(e);
    return false;
  } finally {
    busy.value = false;
  }
}
defineExpose({ saveDraft: () => save(false) });
</script>

<template>
  <SectionCard
    :title="
      current
        ? `${current.group} · 已填写 ${filled} / ${current.total}`
        : '运营方案填写'
    "
    :subtitle="
      current?.status === 'finalized'
        ? '本批次已结束填写，仅展示已保存的运营方案。'
        : '逐条填写处理方式，仅显示当前任务分配给你的库存明细。'
    "
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      v-if="transferred"
      title="商品已转交给新的负责人，请返回待办查看其余任务。"
      type="success"
      :closable="false"
    />
    <el-alert
      v-if="current?.returnNote"
      :title="current.returnNote.note"
      type="warning"
      :closable="false"
    />
    <div class="editor-tools">
      <el-button
        v-if="!readonly"
        class="studio-ghost"
        :disabled="busy"
        @click="pullLedger"
        >载入台账最新方案</el-button
      >
      <el-button class="studio-ghost" :disabled="busy" @click="load"
        >重新载入当前方案</el-button
      >
      <div v-if="!readonly">
        <el-button
          class="studio-primary"
          :disabled="busy || !current"
          @click="save(false)"
          >保存草稿</el-button
        ><el-button
          class="studio-primary"
          :disabled="busy || !current || !!current.openFeedbackCount"
          @click="save(true)"
          >填写完成，提交给采购</el-button
        >
      </div>
    </div>
    <el-alert
      v-if="current?.openFeedbackCount"
      type="warning"
      :closable="false"
      title="有分配反馈等待采购处理。可继续填写其他明细并保存草稿，处理完成后再提交。"
    />
    <el-table
      v-if="current?.feedback?.length"
      :data="current.feedback"
      class="clearance-data-table studio-table"
    >
      <el-table-column label="反馈明细" min-width="180"
        ><template #default="{ row }">{{
          row.skus.join("、")
        }}</template></el-table-column
      >
      <el-table-column prop="reason" label="反馈原因" min-width="200" />
      <el-table-column label="处理结果" min-width="200"
        ><template #default="{ row }"
          >{{
            row.status === "open"
              ? "待采购处理"
              : row.status === "reassigned"
                ? `已调整给${row.targetName}`
                : "保留原分配"
          }}
          {{ row.resolution }}</template
        ></el-table-column
      >
    </el-table>
    <el-alert
      v-if="current?.status === 'finalized'"
      title="采购已生成第四步处置文件，本填写任务已结束，当前仅供查看。如需修改，请联系采购在未发起审批时返回第三步。"
      type="info"
      :closable="false"
    />
    <el-alert
      v-if="current?.status === 'submitted'"
      title="本组方案已提交，当前为只读。如需修改，请联系采购退回。"
      type="success"
      :closable="false"
    />
    <p v-if="dirty" class="muted">有尚未保存的修改。</p>
    <el-table
      :data="rows"
      class="clearance-data-table studio-table"
      :inert="busy || undefined"
      empty-text="暂无可填写明细"
    >
      <el-table-column label="SKU" width="180"
        ><template #default="{ row }"
          >{{ row.SKU
          }}<PurchasePlans
            :context="{ taskId, rowId: row.rowId }"
            :label="`查看${row.SKU}采购计划`" /></template></el-table-column
      ><el-table-column prop="品名" label="品名" min-width="240" />
      <el-table-column prop="120天以上库存" label="120天以上库存" width="150" />
      <el-table-column
        prop="120天以上库存金额总"
        label="120天以上库存金额"
        width="180"
        :formatter="row => moneyText(row['120天以上库存金额总'])"
      />
      <el-table-column label="运营方案（空白默认延长）" min-width="350"
        ><template #default="{ row }"
          ><PlanChoice
            v-if="!readonly"
            v-model="plans[row.rowId]"
            :saved-value="row.运营方案"
            :label="`${row.SKU}处理方案`"
            :product-context="{ taskId, rowId: row.rowId }"
            @transferred="afterTransfer(row.rowId)"
            @update:model-value="dirty = true"
          /><span v-else>{{
            row.运营方案 || "空白（默认延长）"
          }}</span></template
        ></el-table-column
      >
    </el-table>
    <el-pagination
      v-model:current-page="page"
      :page-size="20"
      :total="current?.total ?? 0"
      :disabled="busy"
      layout="total, prev, pager, next"
    />
  </SectionCard>
</template>
<style scoped>
.editor-tools {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding-bottom: 20px;
}
.muted {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
</style>
