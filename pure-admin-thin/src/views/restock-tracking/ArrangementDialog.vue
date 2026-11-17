<script setup lang="ts">
import { onBeforeUnmount, reactive, ref } from "vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import { saveTrackArrangement, type TrackTask } from "@/api/restock-tracking";
const props = defineProps<{ batchId: number; task: TrackTask }>();
const emit = defineEmits<{ close: []; saved: [] }>();
const form = reactive({
  priority: props.task.arrangement!.priority,
  note: props.task.arrangement!.note,
  version: props.task.arrangement!.version
});
const saving = ref(false),
  error = ref("");
let alive = true;
onBeforeUnmount(() => {
  alive = false;
});
async function save() {
  saving.value = true;
  error.value = "";
  try {
    await saveTrackArrangement(props.batchId, props.task.id, form);
    if (alive) emit("saved");
  } catch (e: any) {
    if (alive)
      error.value = e?.response?.data?.detail || e?.message || "保存失败";
  } finally {
    if (alive) saving.value = false;
  }
}
</script>
<template>
  <el-dialog
    :model-value="true"
    title="安排本批优先级和备注"
    width="min(600px, calc(100vw - 32px))"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    :show-close="!saving"
    @close="emit('close')"
  >
    <div :inert="saving || undefined">
      <p class="arrangement-help">
        {{ task.productName || task.sellerSku }} · {{ task.store }}
      </p>
      <el-form label-position="top">
        <el-form-item label="本批人工优先级"
          ><el-radio-group v-model="form.priority"
            ><el-radio-button
              v-for="p in ['优先', '正常', '靠后']"
              :key="p"
              :value="p"
              >{{ p }}</el-radio-button
            ></el-radio-group
          ></el-form-item
        >
        <el-form-item label="你的安排或备注"
          ><el-input
            v-model="form.note"
            type="textarea"
            :rows="5"
            maxlength="1000"
            show-word-limit
            placeholder="例如：先补这个款；等活动结束再核对；希望和另一款一起发。"
            aria-label="你的安排或备注"
        /></el-form-item>
      </el-form>
      <p class="arrangement-help">
        优先级用于本批列表排序，也用于从本批创建发货计划时的选货顺序；不会改变数量、系统紧急程度或期限。备注供人工参考，不会自动执行。要改数量或暂缓，请点“处理备货建议”。
      </p>
    </div>
    <NoticeBar v-if="error" tone="warning">{{ error }}</NoticeBar>
    <template #footer
      ><el-button class="studio-ghost" :disabled="saving" @click="emit('close')"
        >取消</el-button
      ><el-button class="studio-primary" :loading="saving" @click="save"
        >保存安排</el-button
      ></template
    >
  </el-dialog>
</template>
<style scoped>
.arrangement-help {
  font-size: var(--text-base);
  line-height: 1.7;
  color: var(--ink-body);
}
</style>
