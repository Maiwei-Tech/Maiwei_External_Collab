<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  assignTodo,
  deleteTodoAttachment,
  type AssignmentInput,
  type AssignmentUser,
  type Priority,
  type TodoAttachment
} from "@/api/todo";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import TodoAttachments from "./TodoAttachments.vue";

const props = defineProps<{ open: boolean; users: AssignmentUser[] }>();
const emit = defineEmits<{ "update:open": [open: boolean]; created: [] }>();
const assignee = ref<number>();
const title = ref("");
const description = ref("");
const dueAt = ref<string | null>(null);
const priority = ref<Priority>("normal");
const sourceUrl = ref("");
const files = ref<TodoAttachment[]>([]);
const submitting = ref(false);
const attachmentBusy = ref(false);
const externalId = ref("");
const attempted = ref<AssignmentInput | null>(null);
const submitError = ref("");
const selected = computed(() =>
  props.users.find(person => person.id === assignee.value)
);
const groups = computed(() => {
  const result = new Map<string, AssignmentUser[]>();
  for (const person of props.users) {
    const department = person.departments[0] || "未分配部门";
    result.set(department, [...(result.get(department) || []), person]);
  }
  return [...result].map(([name, users]) => ({ name, users }));
});
watch(
  () => props.open,
  open => {
    if (open) {
      assignee.value = undefined;
      title.value =
        description.value =
        sourceUrl.value =
        submitError.value =
          "";
      dueAt.value = null;
      priority.value = "normal";
      files.value = [];
      attempted.value = null;
      externalId.value = crypto.randomUUID();
    } else if (files.value.length && !attempted.value) {
      const staged = files.value;
      files.value = [];
      void Promise.allSettled(
        staged.map(file => deleteTodoAttachment(file.id))
      );
    }
  }
);

async function submit() {
  if (submitting.value || attachmentBusy.value) return;
  if (!assignee.value || !title.value.trim()) {
    ElMessage.warning("请先选择执行人并填写待办标题");
    return;
  }
  attempted.value ??= {
    external_id: externalId.value,
    assignee_user_id: assignee.value,
    title: title.value.trim(),
    description: description.value,
    due_at: dueAt.value,
    priority: priority.value,
    source_url: sourceUrl.value.trim() || null,
    attachment_ids: files.value.map(file => file.id)
  };
  submitting.value = true;
  submitError.value = "";
  try {
    const response = await assignTodo(attempted.value);
    const result = (response as any).data ?? response;
    files.value = [];
    emit("created");
    emit("update:open", false);
    if (result.notification_status === "sent")
      ElMessage.success("待办已创建，飞书通知已发送");
    else ElMessage.warning("待办已创建；飞书通知状态请在“我指派的”中查看");
  } catch (error: any) {
    const status = error?.response?.status;
    if (status && status < 500) {
      attempted.value = null;
      const detail = error?.response?.data?.detail;
      submitError.value =
        typeof detail === "string"
          ? detail
          : "创建未成功，请核对执行人、标题和链接格式";
    } else {
      submitError.value =
        "提交结果待确认，请保持原内容重试，或先到“我指派的”核对；不会因相同请求重复建单。";
    }
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <el-drawer
    :model-value="open"
    title="指派待办"
    class="studio-drawer assignment-drawer"
    append-to-body
    destroy-on-close
    size="560px"
    :close-on-click-modal="!submitting && !attachmentBusy"
    :close-on-press-escape="!submitting && !attachmentBusy"
    :show-close="!submitting && !attachmentBusy"
    @update:model-value="emit('update:open', $event)"
  >
    <div class="assignment-content">
      <NoticeBar
        title="创建后通知执行人"
        description="待办将出现在对方首页与待办列表，由“雅典娜”发送标准飞书卡片。"
      />
      <el-form
        label-position="top"
        :disabled="submitting || !!attempted"
        @submit.prevent="submit"
      >
        <el-form-item label="执行人" required>
          <el-select
            v-model="assignee"
            filterable
            placeholder="搜索所负责范围内的员工"
            class="full-width"
          >
            <el-option-group
              v-for="group in groups"
              :key="group.name"
              :label="`${group.name}（${group.users.length}）`"
            >
              <el-option
                v-for="person in group.users"
                :key="person.id"
                :value="person.id"
                :label="`${person.name}（#${person.id}）`"
              />
            </el-option-group>
          </el-select>
        </el-form-item>
        <el-form-item label="待办标题" required
          ><el-input
            v-model="title"
            maxlength="200"
            show-word-limit
            placeholder="写清楚需要对方完成什么"
        /></el-form-item>
        <el-form-item label="说明"
          ><el-input
            v-model="description"
            type="textarea"
            :rows="4"
            maxlength="10000"
            placeholder="补充背景、要求或验收方式"
        /></el-form-item>
        <div class="assignment-fields">
          <el-form-item label="截止时间（北京时间）"
            ><el-date-picker
              v-model="dueAt"
              type="datetime"
              value-format="YYYY-MM-DDTHH:mm:ss"
              placeholder="可不设置"
              class="full-width"
          /></el-form-item>
          <el-form-item label="优先级"
            ><el-select v-model="priority"
              ><el-option label="普通" value="normal" /><el-option
                label="高"
                value="high" /><el-option label="低" value="low" /></el-select
          ></el-form-item>
        </div>
        <el-form-item label="业务来源链接"
          ><el-input
            v-model="sourceUrl"
            maxlength="2000"
            placeholder="可填写相关单据或业务页面的HTTP(S)链接"
        /></el-form-item>
      </el-form>
      <section>
        <h3 class="section-label">附件</h3>
        <TodoAttachments
          v-model:files="files"
          :editable="!submitting && !attempted"
          @busy="attachmentBusy = $event"
        />
      </section>
      <div v-if="selected" class="assignment-confirmation">
        执行人：{{ selected.name }} ·
        {{
          selected.departments.join(" / ") || "未分配部门"
        }}。完成状态由执行人在门户更新，可在“我指派的”查看。
      </div>
      <NoticeBar v-if="submitError" tone="warning" :description="submitError" />
    </div>
    <template #footer
      ><el-button
        class="studio-ghost"
        :disabled="submitting || attachmentBusy"
        @click="emit('update:open', false)"
        >取消</el-button
      ><el-button
        class="studio-primary"
        :loading="submitting"
        :disabled="attachmentBusy || !assignee || !title.trim()"
        @click="submit"
        >{{
          attempted && !submitting ? "按原内容重试" : "创建并通知"
        }}</el-button
      ></template
    >
  </el-drawer>
</template>

<style scoped lang="scss">
.assignment-content {
  display: flex;
  flex-direction: column;
  gap: 18px;
  font-size: var(--text-base);
}
.assignment-fields {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 16px;
}
.full-width {
  width: 100%;
}
.section-label {
  margin: 0 0 8px;
  color: var(--ink-strong);
  font-size: var(--text-base);
  font-weight: 600;
}
.assignment-confirmation {
  font-size: var(--text-reading);
  color: var(--ink-muted);
  line-height: 1.7;
}
@media (max-width: 600px) {
  .assignment-fields {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }
}
</style>
