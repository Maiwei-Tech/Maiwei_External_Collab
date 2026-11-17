<script setup lang="ts">
import "./clearance-ui.scss";
import { computed, ref } from "vue";
import dayjs from "dayjs";
import SectionCard from "@/components/portal/SectionCard.vue";
import {
  clearanceError,
  refreshTransferFiles,
  type ClearanceResult
} from "@/api/procurement-clearance";
const props = defineProps<{ record: ClearanceResult; readonly?: boolean }>();
const emit = defineEmits<{
  changed: [];
  download: [key: string, name: string];
  working: [value: boolean];
}>();
const busy = ref(false);
const error = ref("");
const gate = computed(
  () => props.record.summary.approvals?.disposal?.executionGate
);
const transfer = computed(() => props.record.summary.transfer);
async function refresh() {
  busy.value = true;
  emit("working", true);
  error.value = "";
  try {
    await refreshTransferFiles(props.record.id);
    emit("changed");
  } catch (e) {
    error.value = clearanceError(e);
    emit("changed");
  } finally {
    busy.value = false;
    emit("working", false);
  }
}
</script>
<template>
  <SectionCard
    title="审批后 · 采购弃置调拨"
    subtitle="演示人员018所在节点通过后开放。仅生成导入文件，由采购进入领星执行调拨，不自动创建调拨单。"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-alert
      :title="gate?.reason || '提交弃置审批后，系统将持续读取审批节点状态。'"
      :type="gate?.eligible ? 'success' : 'info'"
      :closable="false"
    />
    <p>
      按审批附件中的弃置SKU查询各仓库当前可用量。可用量调拨取本次实时查询值，可能与申请时库存不同；为0的SKU不进入导入文件。刷新不会变更已提交的审批附件。
    </p>
    <el-button
      v-if="!readonly"
      class="studio-primary"
      :loading="busy"
      :disabled="!gate?.eligible"
      @click="refresh"
      >刷新可用量并生成五仓文件</el-button
    >
    <p v-if="transfer">
      库存查询时间：{{
        dayjs(transfer.queriedAt).format("YYYY-MM-DD HH:mm:ss")
      }}
      · 来源：领星实时接口。文件是该次查询快照，下载前可再次刷新。
    </p>
    <el-table
      v-if="transfer"
      :data="transfer.files"
      class="clearance-data-table studio-table"
    >
      <el-table-column prop="warehouse" label="出库仓库" min-width="150" />
      <el-table-column prop="rows" label="导入SKU数" width="110" />
      <el-table-column prop="quantity" label="调拨可用量" width="120" />
      <el-table-column prop="zeroRows" label="零可用SKU数" width="130" />
      <el-table-column label="操作" width="140"
        ><template #default="{ row }"
          ><el-button
            class="studio-primary"
            :disabled="busy || !gate?.eligible"
            @click="
              emit(
                'download',
                'transfer_' + (row.key === 'distribution' ? 'dist' : row.key),
                row.name
              )
            "
            >下载导入文件</el-button
          ></template
        ></el-table-column
      >
    </el-table>
    <el-button
      v-if="transfer"
      class="studio-primary"
      :disabled="busy || !gate?.eligible"
      @click="emit('download', 'transfer_all', '弃置调拨导入五仓.zip')"
      >打包下载五个文件</el-button
    >
  </SectionCard>
</template>
