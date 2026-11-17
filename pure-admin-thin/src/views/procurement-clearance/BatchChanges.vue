<script setup lang="ts">
import { ref } from "vue";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
import ProductIdentity from "./ProductIdentity.vue";
const props = defineProps<{ id: string }>();
const open = ref(false),
  busy = ref(false),
  error = ref(""),
  page = ref(1),
  data = ref<any>();
async function load() {
  open.value = true;
  busy.value = true;
  error.value = "";
  try {
    data.value = await http.request(
      "get",
      `/api/procurement-clearance/conversions/${props.id}/daily-changes`,
      { params: { page: page.value } }
    );
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <el-button class="studio-ghost" :loading="busy" @click="load"
    >核对日常信息变化</el-button
  >
  <el-dialog
    v-model="open"
    class="clearance-dialog"
    title="本批次与当前日常信息的差异"
    width="min(1120px,96vw)"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <template v-if="data">
      <el-alert
        :title="
          data.locked
            ? '本批次已发起审批，审批快照保持原版本；以下差异仅供查看。'
            : '差异不会自动覆盖本批次；请核对后在明细中修改商品信息，或载入最新日常方案。'
        "
        type="info"
        :closable="false"
      />
      <p>
        共
        {{ data.total }}
        款商品有数量、方案或删除状态差异。当前数量含仍有效的人工修正；审批版本与日常版本分别保留。
      </p>
      <el-alert
        v-if="data.unavailable"
        :title="`${data.unavailable} 款商品没有可对应的日常记录，未认定为数据一致。`"
        type="warning"
        :closable="false"
      />
      <el-table
        v-loading="busy"
        :data="data.items"
        class="clearance-data-table studio-table"
        empty-text="当前批次与日常库存数量、方案及删除状态一致"
      >
        <el-table-column label="商品" min-width="250"
          ><template #default="{ row }"
            ><ProductIdentity
              :sku="row.sku"
              :name="row.name"
              :image-url="row.imageUrl"
              ><span>{{ row.warehouse }}</span></ProductIdentity
            ></template
          ></el-table-column
        >
        <el-table-column label="在仓数量" min-width="130" align="right"
          ><template #default="{ row }"
            >批次 {{ row.stock }}<br />日常 {{ row.currentStock }}</template
          ></el-table-column
        >
        <el-table-column label="超120天数量" min-width="140" align="right"
          ><template #default="{ row }"
            >批次 {{ row.aged120 }}<br />日常 {{ row.currentAged120 }}</template
          ></el-table-column
        >
        <el-table-column label="方案变化" min-width="250"
          ><template #default="{ row }"
            ><div>
              批次：{{ row.plans.filter(Boolean).join("；") || "空白" }}
            </div>
            <div>日常：{{ row.currentPlan || "空白" }}</div>
            <el-tag v-if="row.excluded" type="warning">日常已删除</el-tag
            ><el-tag v-if="row.quantityCorrectionActive" type="info"
              >含人工数量</el-tag
            ></template
          ></el-table-column
        >
      </el-table>
      <el-pagination
        v-model:current-page="page"
        :total="data.total"
        :page-size="20"
        layout="total, prev, pager, next"
        @current-change="load"
      />
    </template>
  </el-dialog>
</template>
