<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ArrowRight } from "@element-plus/icons-vue";
import type { Staff, Task } from "@/api/supply-chain";
import AssetImage from "./AssetImage.vue";
import {
  displayValue,
  uploadTime,
  cancellationNotice,
  requirementSummary,
  lingxingLabel,
  registrationAlert,
  taskStatusLabel,
  statusTone,
  writebackLabels
} from "./logic";

const props = defineProps<{
  task: Task;
  staff: Staff[];
  canAssign: boolean;
  selected: boolean;
  selectionActive: boolean;
}>();
const emit = defineEmits<{
  open: [id: number];
  select: [task: Task, checked: boolean];
  assign: [task: Task, assigneeId: number];
}>();
const assigneeId = ref<number>();
const cancellation = computed(() => cancellationNotice(props.task));
watch(
  () => [props.task.id, props.task.version, props.task.assignee_id],
  () => {
    assigneeId.value = props.task.assignee_id ?? undefined;
  },
  { immediate: true }
);
</script>

<template>
  <article
    :class="['sc-task-card', { 'is-selected': selected }]"
    :data-task-id="task.id"
  >
    <div class="sc-card-status">
      <el-checkbox
        v-if="canAssign"
        :model-value="selected"
        :aria-label="`选择 ${task.sku}`"
        @change="emit('select', task, Boolean($event))"
      />
      <el-tag :type="statusTone(task.status)" effect="light">{{
        taskStatusLabel(task)
      }}</el-tag>
    </div>
    <button
      class="sc-card-media"
      :aria-label="`查看 ${task.sku} 产品资料`"
      @click="emit('open', task.id)"
    >
      <AssetImage
        class="sc-card-image"
        :asset-id="task.image_asset_id"
        :fallback-src="task.source_data?.main_image_url"
        :alt="task.product_name || task.sku"
      />
      <span class="sc-image-label">商品主图</span>
    </button>
    <div class="sc-card-body">
      <button class="sc-card-title" @click="emit('open', task.id)">
        <span class="sc-card-sku sc-mono">{{ task.sku }}</span>
        <span class="sc-card-name">{{
          task.product_name || "未填写产品名称"
        }}</span>
      </button>
      <el-tag
        class="sc-lingxing-tag"
        :type="task.lingxing_status === 'uploaded' ? 'success' : 'info'"
        >{{ lingxingLabel(task.lingxing_status) }}</el-tag
      >
      <el-tag
        v-if="registrationAlert(task.registration_status)"
        class="sc-lingxing-tag"
        type="danger"
        >{{ registrationAlert(task.registration_status) }}</el-tag
      >
      <dl class="sc-card-people">
        <div>
          <dt>
            {{
              task.workflow_version === 2 && task.status === "pending_review"
                ? "审核运营"
                : "运营"
            }}
          </dt>
          <dd>
            {{
              (task.workflow_version === 2 && task.status === "pending_review"
                ? task.reviewer_name || task.requester_name
                : task.requester_name) || "未提供"
            }}
          </dd>
        </div>
        <div v-if="task.assignee_name && task.workflow_version !== 3">
          <dt>寻源</dt>
          <dd>{{ task.assignee_name || "待分配" }}</dd>
        </div>
      </dl>
      <div class="sc-card-meta" title="上传时间（北京时间）">
        <span>上传 {{ uploadTime(task.uploaded_at) }}</span>
      </div>
      <dl class="sc-card-requirements">
        <div>
          <dt>尺寸范围</dt>
          <dd>{{ displayValue(task.requirements?.["尺寸范围"]) }}</dd>
        </div>
        <div>
          <dt>重量范围</dt>
          <dd>{{ displayValue(task.requirements?.["重量范围"]) }}</dd>
        </div>
        <div>
          <dt>首批数量</dt>
          <dd>{{ displayValue(task.requirements?.["预计首批采购量"]) }}</dd>
        </div>
        <div>
          <dt>成本含运费</dt>
          <dd>
            {{ displayValue(task.requirements?.["产品成本范围（含物流费）"]) }}
          </dd>
        </div>
      </dl>
      <el-tooltip
        :content="requirementSummary(task.requirements || {})"
        placement="top"
      >
        <p class="sc-card-description">
          {{ requirementSummary(task.requirements || {}) }}
        </p>
      </el-tooltip>
      <p v-if="cancellation" class="sc-card-cancellation">
        <strong>取消原因：</strong>{{ cancellation.reason || "未记录取消原因" }}
      </p>
      <div v-if="![2, 3].includes(task.workflow_version)" class="sc-card-meta">
        <span
          v-if="task.status === 'approved'"
          :class="{
            'sc-danger': ['failed', 'conflict', 'unmatched'].includes(
              task.writeback_status
            )
          }"
          >{{ writebackLabels[task.writeback_status] || "未回写" }}</span
        >
      </div>
    </div>
    <footer class="sc-card-footer">
      <span class="sc-muted">交付 {{ task.due_date || "未设定" }}</span>
      <el-button
        text
        :icon="ArrowRight"
        :aria-label="`查看 ${task.sku} 详情`"
        @click="emit('open', task.id)"
        >{{
          task.status === "cancelled"
            ? "查看取消原因"
            : task.status === "rejected"
              ? "查看否决原因"
              : task.status === "needs_info"
                ? "查看待补需求"
                : task.status === "returned"
                  ? "查看修改要求"
                  : "需求资料"
        }}</el-button
      >
    </footer>
    <div v-if="canAssign" class="sc-card-assignment" :inert="selectionActive">
      <el-select
        v-model="assigneeId"
        filterable
        placeholder="选择寻源员工"
        :aria-label="`分配 ${task.sku} 给员工`"
      >
        <el-option
          v-for="person in staff"
          :key="person.id"
          :value="person.id"
          :label="person.name"
        />
      </el-select>
      <el-button
        type="primary"
        :disabled="
          !assigneeId || assigneeId === task.assignee_id || selectionActive
        "
        @click="emit('assign', task, assigneeId)"
      >
        {{ task.assignee_id ? "改派" : "分配" }}
      </el-button>
    </div>
  </article>
</template>
