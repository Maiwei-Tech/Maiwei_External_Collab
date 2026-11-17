<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { ElMessage } from "element-plus";
import { addApprovalComment, getApprovalInstance } from "@/api/approval";
import ApprovalActionBar from "./components/ApprovalActionBar.vue";
import ApprovalTimeline from "./components/ApprovalTimeline.vue";
import DynamicApprovalForm from "./components/DynamicApprovalForm.vue";
import type { ApprovalFormSchema, ApprovalInstanceDetail } from "./types";

defineOptions({ name: "ApprovalDetail" });

const route = useRoute();
const loading = ref(false);
const detail = ref<ApprovalInstanceDetail | null>(null);
const commentText = ref("");
const commentBusy = ref(false);

async function load() {
  loading.value = true;
  try {
    detail.value = await getApprovalInstance(Number(route.params.id));
  } catch (error: any) {
    ElMessage.error(error?.message || "加载失败");
  } finally {
    loading.value = false;
  }
}

async function submitComment() {
  if (!detail.value || !commentText.value.trim()) return;
  commentBusy.value = true;
  try {
    await addApprovalComment(detail.value.id, {
      text: commentText.value.trim()
    });
    commentText.value = "";
    await load();
    ElMessage.success("评论已提交");
  } catch (error: any) {
    ElMessage.error(error?.message || "评论失败");
  } finally {
    commentBusy.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div v-loading="loading" class="detail-page">
    <template v-if="detail">
      <div class="detail-head">
        <div>
          <h2>{{ detail.title }}</h2>
          <p>
            {{ detail.code }} · {{ detail.initiator }} · {{ detail.createdAt }}
          </p>
        </div>
        <el-tag effect="plain">{{ detail.status }}</el-tag>
      </div>
      <section>
        <h3>审批详情</h3>
        <DynamicApprovalForm
          :model-value="detail.formData"
          :schema="
            (detail.versionSnapshot.form_schema || {
              fields: []
            }) as ApprovalFormSchema
          "
          readonly
        />
      </section>
      <section>
        <h3>审批记录</h3>
        <ApprovalTimeline :nodes="detail.nodes" :tasks="detail.tasks" />
      </section>
      <section>
        <ApprovalActionBar
          :tasks="detail.currentTasks"
          :can-act-task-ids="detail.canActTaskIds"
          @done="load"
        />
      </section>
      <section>
        <h3>评论</h3>
        <div class="comment-box">
          <el-input
            v-model="commentText"
            type="textarea"
            :rows="3"
            placeholder="补充说明或沟通记录"
          />
          <el-button
            type="primary"
            :loading="commentBusy"
            :disabled="!commentText.trim()"
            @click="submitComment"
          >
            提交评论
          </el-button>
        </div>
        <div v-if="detail.comments?.length" class="comment-list">
          <div
            v-for="comment in detail.comments"
            :key="comment.id"
            class="comment-item"
          >
            <div>
              <strong>{{ comment.author }}</strong>
              <span>{{ comment.createdAt }}</span>
            </div>
            <p>{{ comment.text }}</p>
          </div>
        </div>
      </section>
    </template>
  </div>
</template>

<style scoped>
.detail-page {
  max-width: 980px;
  margin: 0 auto;
  padding: 16px;
}
.detail-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin-bottom: 14px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}
h2 {
  margin: 0;
  font-size: 18px;
  color: var(--ink-strong);
}
p {
  margin: 6px 0 0;
  color: var(--ink-muted);
  font-size: 13px;
}
section {
  margin-top: 16px;
}
h3 {
  margin: 0 0 10px;
  font-size: 15px;
  color: var(--ink-strong);
}
.comment-box {
  display: grid;
  gap: 8px;
  justify-items: end;
  padding: 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
}
.comment-list {
  display: grid;
  gap: 8px;
  margin-top: 10px;
}
.comment-item {
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--surface-panel);
}
.comment-item div {
  display: flex;
  gap: 8px;
  align-items: center;
}
.comment-item strong {
  color: var(--ink-strong);
  font-size: 14px;
}
.comment-item span {
  color: var(--ink-muted);
  font-size: 12px;
}
.comment-item p {
  margin: 6px 0 0;
  color: var(--ink-body);
  font-size: 14px;
}
</style>
