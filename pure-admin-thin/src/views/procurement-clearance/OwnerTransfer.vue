<script setup lang="ts">
import { ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { http } from "@/utils/http";
import { clearanceError } from "@/api/procurement-clearance";
import type { ProductContext } from "./product-context";
import ProductIdentity from "./ProductIdentity.vue";
const props = defineProps<{ context: ProductContext | null }>();
const emit = defineEmits<{ close: []; transferred: [] }>();
const data = ref<any>();
const people = ref<
  { id: number; name: string; group: string; account?: string }[]
>([]);
const target = ref<number>();
const busy = ref(false),
  searching = ref(false),
  error = ref("");
let request = 0,
  searchTurn = 0;
watch(
  () => props.context,
  async value => {
    const turn = ++request;
    searchTurn++;
    searching.value = false;
    data.value = undefined;
    target.value = undefined;
    people.value = [];
    error.value = "";
    if (!value) return;
    busy.value = true;
    try {
      const result = await http.request<any>(
        "post",
        "/api/procurement-clearance/product-context",
        { data: value }
      );
      if (turn === request) {
        data.value = result;
        await search("");
      }
    } catch (e) {
      if (turn === request) error.value = clearanceError(e);
    } finally {
      if (turn === request) busy.value = false;
    }
  },
  { immediate: true }
);
async function search(q: string) {
  const turn = ++searchTurn;
  if (!props.context) {
    people.value = [];
    return;
  }
  searching.value = true;
  error.value = "";
  const selected = people.value.find(p => p.id === target.value);
  try {
    const result = await http.request<any>(
      "post",
      "/api/procurement-clearance/product-context/assignees",
      { data: props.context, params: { q: q.trim() } }
    );
    if (turn === searchTurn) {
      people.value = result.items;
      if (selected && !people.value.some(p => p.id === selected.id)) {
        people.value.unshift(selected);
      }
    }
  } catch (e) {
    if (turn === searchTurn) error.value = clearanceError(e);
  } finally {
    if (turn === searchTurn) searching.value = false;
  }
}
async function confirm() {
  const person = people.value.find(p => p.id === target.value);
  if (!person || !data.value || !props.context) return;
  const context = { ...props.context };
  const version = data.value.version,
    contextVersion = data.value.contextVersion;
  try {
    await ElMessageBox.confirm(
      `将 ${data.value.sku}（${data.value.warehouse}）转交给${person.name}处理运营方案？确认后立即生效，无需采购确认；已保存的有效方案保留。`,
      "确认负责人转交",
      {
        confirmButtonText: "确认转交",
        cancelButtonText: "返回核对",
        type: "warning"
      }
    );
  } catch {
    return;
  }
  if (
    JSON.stringify(context) !== JSON.stringify(props.context) ||
    version !== data.value?.version ||
    contextVersion !== data.value?.contextVersion
  ) {
    error.value = "商品或任务已更新，请重新核对后转交";
    return;
  }
  busy.value = true;
  error.value = "";
  try {
    const result = await http.request<any>(
      "post",
      "/api/procurement-clearance/product-context/transfer",
      {
        data: {
          context,
          version,
          contextVersion,
          targetId: person.id
        }
      }
    );
    ElMessage.success(`已转交给${result.toName}；已发起审批的版本保留`);
    emit("transferred");
    emit("close");
  } catch (e) {
    error.value = clearanceError(e);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <el-dialog
    :model-value="!!context"
    title="负责人分配错误 · 确认转交"
    width="min(620px, 94vw)"
    class="clearance-dialog"
    append-to-body
    :close-on-click-modal="false"
    :show-close="!busy"
    :close-on-press-escape="!busy"
    @close="emit('close')"
  >
    <ProductIdentity
      v-if="data"
      :sku="data.sku"
      :name="data.name"
      :image-url="data.imageUrl"
    />
    <p v-if="data">{{ data.warehouse }}</p>
    <p>
      选择正确负责人并确认后，商品直接转交给对方；其他商品和已发起审批的版本保留。
    </p>
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <label class="transfer-field"
      ><span>正确负责人（必选）</span>
      <el-select
        v-model="target"
        filterable
        remote
        remote-show-suffix
        :remote-method="search"
        :loading="searching"
        :disabled="busy || !data"
        placeholder="请选择负责人，可输入姓名模糊搜索"
        aria-label="正确负责人"
        clearable
      >
        <el-option
          v-for="person in people"
          :key="person.id"
          :value="person.id"
          :label="`${person.name} · ${person.group || '部门待核对'}${person.account ? `（${person.account}）` : ''}`"
        />
      </el-select>
    </label>
    <template #footer
      ><el-button class="studio-ghost" :disabled="busy" @click="emit('close')"
        >取消</el-button
      ><el-button
        class="studio-primary"
        :disabled="!target || !data"
        :loading="busy"
        @click="confirm"
        >确认转交</el-button
      ></template
    >
  </el-dialog>
</template>
<style scoped>
.transfer-field {
  display: grid;
  gap: 8px;
}
.transfer-field :deep(.el-select) {
  width: 100%;
}
</style>
