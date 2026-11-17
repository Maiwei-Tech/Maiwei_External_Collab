<script setup lang="ts">
/**
 * 改指派 —— 角色 + 搜人两个字段。
 *
 * 此前抽屉里那个下拉只改角色、人原样带回:点「指给采购」,负责人还是原来那个运营。
 * 这里把人也换掉。候选来自 /assignee-options(仓库操作台 / 当前负责人可调)。
 */
import { ref, watch } from "vue";
import { listAssigneeOptions, type OwnerRole } from "@/api/warehouse-exception";

defineOptions({ name: "ExceptionOwnerPicker" });

const props = defineProps<{
  modelValue: boolean;
  role: OwnerRole | null;
  ownerId: number | null;
  ownerName: string | null;
  saving: boolean;
}>();
const emit = defineEmits<{
  (e: "update:modelValue", v: boolean): void;
  (
    e: "save",
    p: { owner_role: OwnerRole; owner_user_id: number; owner_name: string }
  ): void;
}>();

const role = ref<OwnerRole>(props.role ?? "purchase");
const userId = ref<number | undefined>(props.ownerId ?? undefined);
const options = ref<{ user_id: number; name: string }[]>([]);
const loading = ref(false);

watch(
  () => props.modelValue,
  open => {
    if (!open) return;
    role.value = props.role ?? "purchase";
    userId.value = props.ownerId ?? undefined;
    options.value =
      props.ownerId && props.ownerName
        ? [{ user_id: props.ownerId, name: props.ownerName }]
        : [];
    search("");
  }
);

async function search(q: string) {
  loading.value = true;
  try {
    const res = await listAssigneeOptions(q);
    const got: { user_id: number; name: string }[] =
      ((res as any).data ?? res)?.options ?? [];
    // 当前负责人要一直在下拉里,否则选中值找不到对应项、显示成一个数字
    if (
      userId.value &&
      props.ownerName &&
      !got.some(o => o.user_id === userId.value)
    )
      got.unshift({ user_id: userId.value, name: props.ownerName });
    options.value = got;
  } catch {
    options.value = [];
  } finally {
    loading.value = false;
  }
}

function save() {
  if (!userId.value) return;
  const name =
    options.value.find(o => o.user_id === userId.value)?.name ??
    props.ownerName ??
    "";
  emit("save", {
    owner_role: role.value,
    owner_user_id: userId.value,
    owner_name: name
  });
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    title="改指派"
    :width="440"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="op-form">
      <div class="op-f">
        <span class="lbl">角色</span>
        <el-radio-group v-model="role">
          <el-radio-button value="purchase">采购</el-radio-button>
          <el-radio-button value="ops">运营</el-radio-button>
          <el-radio-button value="qc">质检</el-radio-button>
        </el-radio-group>
      </div>
      <div class="op-f">
        <span class="lbl">指给谁</span>
        <el-select
          v-model="userId"
          filterable
          remote
          clearable
          :remote-method="search"
          :loading="loading"
          placeholder="搜姓名"
          style="width: 100%"
        >
          <el-option
            v-for="o in options"
            :key="o.user_id"
            :label="o.name"
            :value="o.user_id"
          />
        </el-select>
      </div>
      <p class="op-hint">
        改完会重新通知新的负责人；不是仓库操作台的话，这单会从你这里消失。
      </p>
    </div>
    <template #footer>
      <el-button @click="emit('update:modelValue', false)">取消</el-button>
      <el-button
        type="primary"
        :loading="saving"
        :disabled="!userId"
        @click="save"
        >改指派并通知</el-button
      >
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
.op-form {
  display: grid;
  gap: 14px;
}
.op-f {
  display: grid;
  gap: 6px;
  .lbl {
    font-size: 13.5px;
    color: var(--ink-muted);
  }
}
.op-hint {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-muted);
}
</style>
