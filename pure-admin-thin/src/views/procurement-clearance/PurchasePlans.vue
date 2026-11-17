<script setup lang="ts">
import { ref, watch } from "vue";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
import type { ProductContext } from "./product-context";
import ProductIdentity from "./ProductIdentity.vue";
const props = defineProps<{ context: ProductContext; label?: string }>();
const opened = ref(false),
  busy = ref(false),
  page = ref(1),
  error = ref("");
const data = ref<any>();
let sequence = 0;
async function load() {
  const turn = ++sequence;
  busy.value = true;
  error.value = "";
  try {
    const result = await http.request<any>(
      "post",
      "/api/procurement-clearance/product-context/plans",
      { data: props.context, params: { page: page.value } }
    );
    if (turn === sequence) data.value = result;
  } catch (e) {
    if (turn === sequence) error.value = clearanceError(e);
  } finally {
    if (turn === sequence) busy.value = false;
  }
}
function open() {
  data.value = undefined;
  page.value = 1;
  opened.value = true;
  void load();
}
watch(page, () => {
  if (opened.value) void load();
});
</script>
<template>
  <el-button
    class="studio-ghost purchase-plan-action"
    :aria-label="label || '查看采购计划'"
    @click="open"
    >查看采购计划</el-button
  >
  <el-dialog
    v-model="opened"
    title="商品采购计划与分配依据"
    width="min(1120px, 96vw)"
    class="clearance-dialog purchase-plans-dialog"
    append-to-body
    @closed="sequence++"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <ProductIdentity
      v-if="data"
      :sku="data.sku"
      :name="data.name"
      :image-url="data.imageUrl"
    />
    <p v-if="data">当前仓库：{{ data.warehouse }}</p>
    <p v-if="data">
      当前负责人：{{ data.assignment.owners.join("、") || "待确认" }}；依据：{{
        data.assignment.basis || "待核对"
      }}
    </p>
    <p v-if="data?.assignment.evidence?.length">
      原始分配命中的计划：{{
        data.assignment.evidence
          .map((r: any) => r.plan_sn || r.planSn)
          .filter(Boolean)
          .join("、")
      }}
    </p>
    <el-alert
      v-if="data?.warning"
      :title="data.warning"
      type="info"
      :closable="false"
    />
    <el-table
      v-loading="busy"
      :data="data?.items || []"
      class="clearance-data-table studio-table"
      empty-text="暂无已同步采购计划，可稍后重试"
    >
      <el-table-column
        prop="plan_sn"
        label="采购计划"
        min-width="150"
      /><el-table-column
        prop="creator_real_name"
        label="创建人"
        width="100"
      /><el-table-column prop="create_time" label="创建时间" min-width="170" />
      <el-table-column
        prop="warehouse_name"
        label="计划仓库"
        min-width="150"
      /><el-table-column
        prop="quantity_plan"
        label="计划数量"
        width="100"
        align="right"
      />
      <el-table-column label="状态" width="130"
        ><template #default="{ row }"
          >{{ row.status_text || row.status
          }}{{
            ![2, -2, "2", "-2"].includes(row.status) ? "（不参与分配）" : ""
          }}</template
        ></el-table-column
      >
      <el-table-column
        prop="plan_remark"
        label="批次备注"
        min-width="180"
      /><el-table-column
        prop="remark"
        label="计划备注"
        min-width="180"
      /><el-table-column prop="synced_at" label="同步时间" min-width="170" />
    </el-table>
    <el-pagination
      v-model:current-page="page"
      :page-size="20"
      :total="data?.total || 0"
      :disabled="busy"
      layout="total, prev, pager, next"
    />
    <template #footer
      ><el-button class="studio-ghost" @click="opened = false"
        >关闭</el-button
      ></template
    >
  </el-dialog>
</template>
<style scoped>
.purchase-plan-action {
  margin: 8px 0 0;
}
</style>
<style>
.el-dialog.purchase-plans-dialog {
  display: flex;
  flex-direction: column;
  max-height: calc(100dvh - 24px);
  margin: 12px auto;
}
.purchase-plans-dialog .el-dialog__body {
  min-height: 0;
  overflow: auto;
}
.purchase-plans-dialog .el-dialog__header,
.purchase-plans-dialog .el-dialog__footer {
  flex-shrink: 0;
}
</style>
