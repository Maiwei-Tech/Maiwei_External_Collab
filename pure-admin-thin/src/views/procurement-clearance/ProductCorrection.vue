<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
import ProductIdentity from "./ProductIdentity.vue";
const props = defineProps<{ identity: string }>();
const emit = defineEmits<{ saved: []; close: [] }>();
const item = ref<any>();
const handlingException = computed(() =>
  String(item.value?.plan?.text || "")
    .trim()
    .startsWith("异常｜原因：")
);
const fields = ref<Record<string, any>>({});
const baseline = ref<Record<string, any>>({});
const people = ref<{ id: number; name: string; group: string }[]>([]);
const note = ref("");
const busy = ref(false),
  error = ref("");
const quantityFields = [
  "可用量",
  "可用锁定量",
  "待到货量",
  "期望待到货量",
  "0-30天库龄",
  "31-60天库龄",
  "61-90天库龄",
  "91-119天库龄",
  "121-150天库龄",
  "151-180天库龄",
  "181天以上库龄"
];
async function searchPeople(q = "") {
  try {
    people.value = (
      await http.request<any>("get", "/api/procurement-clearance/assignees", {
        params: { q }
      })
    ).items;
  } catch (e) {
    error.value = clearanceError(e);
  }
}
async function load() {
  if (!props.identity) return;
  busy.value = true;
  error.value = "";
  note.value = "";
  try {
    item.value = await http.request<any>(
      "get",
      `/api/procurement-clearance/daily-products/${props.identity}`
    );
    const r = item.value;
    fields.value = {
      品名: r.name,
      单价: r.price ?? undefined,
      组别: r.group || "",
      isChild: r.isChild,
      ownerIds: r.assignedOwnerIds || [],
      可用量: r.available || 0,
      可用锁定量: r.locked || 0,
      待到货量: r.pendingArrival || 0,
      期望待到货量: r.expectedArrival || 0,
      ...r.ages
    };
    baseline.value = JSON.parse(JSON.stringify(fields.value));
    await searchPeople();
  } catch (e) {
    error.value = clearanceError(e);
    item.value = undefined;
  } finally {
    busy.value = false;
  }
}
async function save(clear = false) {
  if (!item.value || !note.value.trim()) {
    error.value = "请填写修改原因";
    return;
  }
  busy.value = true;
  error.value = "";
  const changed = Object.fromEntries(
    Object.entries(fields.value).filter(
      ([k, v]) => JSON.stringify(v) !== JSON.stringify(baseline.value[k])
    )
  );
  try {
    await http.request(
      "put",
      `/api/procurement-clearance/daily-products/${props.identity}`,
      {
        data: {
          version: item.value.version,
          fields: clear
            ? {}
            : {
                ...changed,
                ...(Object.prototype.hasOwnProperty.call(changed, "单价")
                  ? { 单价: changed["单价"] ?? null }
                  : {})
              },
          note: note.value,
          clear,
          complete_exception: !clear && handlingException.value
        }
      }
    );
    ElMessage.success(
      !clear && handlingException.value
        ? "商品信息已保存，异常已完成处理并清空当前异常方案"
        : "商品信息已保存"
    );
    emit("saved");
    emit("close");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
watch(() => props.identity, load, { immediate: true });
</script>
<template>
  <el-dialog
    class="clearance-dialog"
    :model-value="!!identity"
    title="修改商品信息"
    width="min(840px, 94vw)"
    :close-on-click-modal="false"
    @close="emit('close')"
  >
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <div v-loading="busy">
      <template v-if="item">
        <ProductIdentity
          :sku="item.sku"
          :name="item.name"
          :image-url="item.imageUrl"
        />
        <p>
          {{ item.warehouse }} · {{ item.sku }} ·
          {{ item.displayCreator || "负责人待核对" }} /
          {{ item.group || "组别待核对" }}
        </p>
        <p class="correction-note">
          数量修正保留到关联批次所需审批完整结束，随后恢复领星最新数量，修正历史与审批附件保留。商品名称、组别、负责人及单价修正继续保留。
        </p>
        <el-alert
          v-if="handlingException"
          :title="`异常原因：${item.plan.reason || item.plan.exception?.reason || ''}`"
          :description="
            item.plan.suggestedOwner || item.plan.exception?.suggestedOwner
              ? `运营建议负责人：${item.plan.suggestedOwner || item.plan.exception?.suggestedOwner}；请核对后在下方重新指定负责人。`
              : '运营未提供建议负责人，请核对商品信息。'
          "
          type="warning"
          :closable="false"
        />
        <el-alert
          v-if="item.quantityReleased"
          title="此前数量修正已随审批完整结束到期，目前显示领星数量。"
          type="info"
          :closable="false"
        />
        <el-table
          v-if="item.quantityCorrectionActive"
          :data="[
            {
              label: '在仓数量',
              raw: item.rawInventory.stock,
              effective: item.stock
            },
            {
              label: '超120天数量',
              raw: item.rawInventory.aged120,
              effective: item.aged120
            }
          ]"
          class="clearance-data-table studio-table"
        >
          <el-table-column prop="label" label="数量依据" /><el-table-column
            prop="raw"
            label="领星最新原始值"
            align="right"
          /><el-table-column
            prop="effective"
            label="当前人工修正值"
            align="right"
          />
        </el-table>
        <el-alert
          v-if="handlingException"
          title="完成异常处理会同时保存商品修正、清空当前异常方案；原异常原因与修改记录保留。核对后无需修改商品时，也可直接完成。"
          type="info"
          :closable="false"
        />
        <el-form label-position="top" :disabled="busy" class="correction-grid">
          <el-form-item label="品名"
            ><el-input v-model="fields['品名']" maxlength="255"
          /></el-form-item>
          <el-form-item label="单价（元，可留空待核对）">
            <el-input-number
              v-model="fields['单价']"
              :min="0"
              :max="1000000000000"
              :precision="2"
              :controls="false"
            />
          </el-form-item>
          <el-form-item label="组别"
            ><el-input v-model="fields['组别']" maxlength="100"
          /></el-form-item>
          <el-form-item label="重新指定负责人（可多选）">
            <el-select
              v-model="fields.ownerIds"
              multiple
              filterable
              remote
              :remote-method="searchPeople"
              placeholder="搜索并选择负责人"
            >
              <el-option
                v-for="person in people"
                :key="person.id"
                :value="person.id"
                :label="`${person.name} · ${person.group}`"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="商品类型"
            ><el-select v-model="fields.isChild"
              ><el-option :value="false" label="成品" /><el-option
                :value="true"
                label="子体" /></el-select
          ></el-form-item>
          <el-form-item
            v-for="field in quantityFields"
            :key="field"
            :label="field"
          >
            <el-input-number
              v-model="fields[field]"
              :min="0"
              :max="1000000000000"
              :controls="false"
            />
          </el-form-item>
          <el-form-item label="修改原因（必填）" class="full"
            ><el-input
              v-model="note"
              type="textarea"
              :rows="2"
              maxlength="1000"
          /></el-form-item>
        </el-form>
        <p class="correction-note">
          在仓、在途、总库存和超120天数量按上述字段计算。修改数量后批次累计费用需另行核对，不会冒充实际费用。
        </p>
        <el-collapse
          ><el-collapse-item title="领星原始数据及最近修改记录">
            <p>
              原始在仓：{{ item.rawInventory.stock }}；原始超120天：{{
                item.rawInventory.aged120
              }}；同步时间：{{ item.rawInventory.queriedAt || "未记录" }}
            </p>
            <div v-for="entry in item.history" :key="entry.version">
              版本 {{ entry.version }} · {{ entry.at }} ·
              {{
                entry.payload.note ||
                entry.payload.plan?.origin ||
                entry.payload.action
              }}
            </div>
          </el-collapse-item></el-collapse
        >
      </template>
    </div>
    <template #footer>
      <el-button :disabled="busy" @click="emit('close')">取消</el-button>
      <el-button
        v-if="item?.manualCorrection"
        :disabled="busy"
        @click="save(true)"
        >清除修正，恢复领星数据</el-button
      >
      <el-button
        class="studio-primary"
        :loading="busy"
        :disabled="!item"
        @click="save()"
        >{{ handlingException ? "完成异常处理" : "保存修正" }}</el-button
      >
    </template>
  </el-dialog>
</template>
<style scoped>
.correction-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0 16px;
}
.full {
  grid-column: 1 / -1;
}
.correction-note {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.correction-grid :deep(.el-input-number) {
  width: 100%;
}
@media (max-width: 640px) {
  .correction-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
