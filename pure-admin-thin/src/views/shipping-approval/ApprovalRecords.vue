<script setup lang="ts">
import { onBeforeUnmount, onDeactivated, ref, watch } from "vue";
import { useUserStoreHook } from "@/store/modules/user";
import type { ShippingApprovalSource } from "@/api/shipping-approval";
import ApprovalPanel from "./ApprovalPanel.vue";

const props = defineProps<{
  active: boolean;
  disabled?: boolean;
  source: ShippingApprovalSource;
  buttonLabel?: string;
  createdOnly?: boolean;
}>();
const user = useUserStoreHook();
const visible = ref(false);
const recovery = ref(false);
const busy = ref(false);
function close() {
  visible.value = false;
}
function open() {
  if (!props.active || props.disabled) return;
  recovery.value = false;
  busy.value = false;
  visible.value = true;
}
watch(
  () => props.active,
  value => {
    if (!value) close();
  }
);
watch(() => user.username, close, { flush: "sync" });
onBeforeUnmount(close);
onDeactivated(close);
</script>

<template>
  <el-button class="studio-ghost" :disabled="disabled || !active" @click="open">
    {{ buttonLabel || "提交发货审批记录" }}
  </el-button>
  <el-drawer
    v-model="visible"
    :title="
      recovery
        ? '处理未完成提交'
        : createdOnly
          ? '已创建的发货审批'
          : '提交发货审批记录'
    "
    class="studio-drawer"
    size="min(1000px, calc(100vw - 24px))"
    append-to-body
    destroy-on-close
    :close-on-click-modal="!recovery || !busy"
    :close-on-press-escape="!recovery || !busy"
    :show-close="!recovery || !busy"
  >
    <el-button
      v-if="createdOnly"
      class="studio-ghost"
      :disabled="recovery && busy"
      @click="recovery = !recovery"
    >
      {{ recovery ? "返回已创建审批" : "处理未完成提交" }}
    </el-button>
    <ApprovalPanel
      v-if="visible"
      :key="recovery ? 'recovery' : 'records'"
      batch-id=""
      :record-source="source"
      :records-only="!recovery"
      :created-only="createdOnly && !recovery"
      :recovery-only="recovery"
      @busy="busy = $event"
    />
  </el-drawer>
</template>
