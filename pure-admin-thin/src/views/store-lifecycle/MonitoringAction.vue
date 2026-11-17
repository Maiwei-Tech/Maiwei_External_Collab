<script setup lang="ts">
import { ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { setShopMonitoring, type Shop } from "@/api/store-lifecycle";
import { errorText } from "./shared";

const props = defineProps<{ shop: Shop; inline?: boolean }>();
const emit = defineEmits<{ refresh: [changed: boolean] }>();
const busy = ref(false);
async function change() {
  const shop = props.shop;
  if (
    busy.value ||
    !shop.capabilities?.manage ||
    typeof shop.monitored !== "boolean" ||
    (shop.monitored && shop.stage === "NURTURING") ||
    !(shop.portal_store_id || shop.identity?.portal_store_id)
  )
    return;
  busy.value = true;
  try {
    if (shop.monitored) {
      try {
        await ElMessageBox.confirm(
          "移出后，门户会停止同步这家店的经营数据，保留历史记录。可在「已移出」列表恢复监控。亚马逊店铺照常经营。",
          `将 ${shop.name} 移出监控？`,
          {
            type: "warning",
            confirmButtonText: "移出监控",
            cancelButtonText: "取消"
          }
        );
      } catch {
        return;
      }
    }
    await setShopMonitoring(shop.id, shop.version, !shop.monitored);
    ElMessage.success(
      shop.monitored
        ? `已将 ${shop.name} 移出监控`
        : `已恢复 ${shop.name} 的监控`
    );
    emit("refresh", true);
  } catch (e) {
    ElMessage.error(errorText(e));
    emit("refresh", false);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <button
    v-if="
      shop.capabilities?.manage &&
      (shop.portal_store_id || shop.identity?.portal_store_id) &&
      typeof shop.monitored === 'boolean'
    "
    type="button"
    :class="inline ? 'sl-row-action' : 'el-button studio-ghost'"
    :disabled="busy || (shop.monitored && shop.stage === 'NURTURING')"
    :title="
      shop.monitored && shop.stage === 'NURTURING'
        ? '新店正在养店，不能移出监控'
        : undefined
    "
    :aria-label="(shop.monitored ? '移出监控 ' : '恢复监控 ') + shop.name"
    @click="change"
  >
    {{ shop.monitored ? "移出监控" : "恢复监控" }}
  </button>
</template>
