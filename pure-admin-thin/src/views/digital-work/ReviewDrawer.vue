<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  getEvidence,
  updateReview,
  type Evidence,
  type Review,
  type Scores
} from "@/api/digital-work";
import { errorText, formatTime, outcomes } from "./constants";
import { dimensions } from "./review-rubric";

const props = defineProps<{ open: boolean; review: Review | null }>();
const emit = defineEmits<{ "update:open": [v: boolean]; changed: [] }>();
const visible = computed({
  get: () => props.open,
  set: v => emit("update:open", v)
});
const row = ref<Review | null>(null),
  evidence = ref<Evidence | null>(null),
  loading = ref(false),
  saving = ref(false),
  error = ref("");
const selfScores = ref<Partial<Scores> | null>(null),
  reviewScores = ref<Partial<Scores> | null>(null),
  selfComment = ref(""),
  reviewComment = ref("");
const blank = (): Partial<Scores> => ({});
function historyText(snapshot: Record<string, unknown>) {
  const describe = (scores: unknown) =>
    !scores
      ? "未填写"
      : dimensions
          .map(d => `${d.label} ${(scores as Scores)[d.key]}分`)
          .join(" · ");
  return `自评：${describe(snapshot.self_scores)}\n自评阐述：${snapshot.self_comment || "未填写"}\n上级评分：${describe(snapshot.reviewer_scores)}\n上级评语：${snapshot.reviewer_comment || "未填写"}\n加权总分：${snapshot.score ?? "待双方评分"}`;
}
const score = computed(() =>
  row.value?.score == null ? "待双方评分" : `${row.value.score.toFixed(2)} / 10`
);
function hydrate(r: Review) {
  row.value = r;
  selfScores.value = r.self_scores ? { ...r.self_scores } : null;
  reviewScores.value = r.reviewer_scores ? { ...r.reviewer_scores } : null;
  selfComment.value = r.self_comment;
  reviewComment.value = r.reviewer_comment;
}
async function loadEvidence() {
  if (!row.value) return;
  const id = row.value.id;
  loading.value = true;
  error.value = "";
  try {
    const value = await getEvidence(id);
    if (props.open && row.value?.id === id) evidence.value = value;
  } catch (e) {
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}
async function save(action: "self" | "review" | "finalize") {
  if (!row.value) return;
  if (action !== "finalize") {
    const scores = action === "self" ? selfScores.value : reviewScores.value;
    const comment = action === "self" ? selfComment.value : reviewComment.value;
    if (
      !scores ||
      dimensions.some(d => scores[d.key] == null) ||
      !comment.trim()
    ) {
      ElMessage.warning("请逐项选择五个分数，并填写评价依据");
      return;
    }
  }
  if (action === "finalize") {
    try {
      await ElMessageBox.confirm(
        `确认 ${row.value.subject_name} ${row.value.month} 的考核？确认后不能覆盖评分。`,
        "确认月度考核",
        {
          type: "warning",
          confirmButtonText: "确认考核",
          cancelButtonText: "返回"
        }
      );
    } catch {
      return;
    }
  }
  saving.value = true;
  try {
    const data: Record<string, unknown> = {
      action,
      version: row.value.version
    };
    if (action !== "finalize")
      Object.assign(data, {
        scores: action === "self" ? selfScores.value : reviewScores.value,
        comment: action === "self" ? selfComment.value : reviewComment.value
      });
    hydrate(await updateReview(row.value.id, data));
    emit("changed");
    await loadEvidence();
    ElMessage.success("考核已保存");
  } catch (e) {
    ElMessage.error(errorText(e));
  } finally {
    saving.value = false;
  }
}
watch(
  () => props.open,
  () => {
    if (props.open && props.review) {
      hydrate(props.review);
      evidence.value = null;
      void loadEvidence();
    }
  }
);
</script>

<template>
  <el-drawer
    v-model="visible"
    :title="row ? `${row.month} · ${row.subject_name}的绩效考核` : '月度绩效'"
    size="min(1000px, 100vw)"
    :close-on-click-modal="false"
    :close-on-press-escape="!saving"
    :show-close="!saving"
  >
    <div v-if="row" class="review-content" :inert="saving">
      <div class="summary">
        <strong>{{ score }}</strong
        ><span>{{ row.status === "finalized" ? "已确认" : "待确认" }}</span
        ><span>{{
          row.template === "employee"
            ? "员工：自评 20% + 主管评 80%"
            : "主管：自评 50% + 经理评 50%"
        }}</span>
      </div>
      <p>
        每项满分 2 分，总分 10 分。总分 ÷ 10
        为本表得分比例；实际绩效金额、系数未配置。
      </p>
      <div class="rubric-wrap">
        <table class="rubric">
          <thead>
            <tr>
              <th>维度</th>
              <th>评分标准</th>
              <th>自评</th>
              <th>上级评分 · {{ row.reviewer_name }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="d in dimensions" :key="d.key">
              <th>{{ d.label }}<small>2 分</small></th>
              <td>
                <p
                  v-for="(text, i) in row.template === 'employee'
                    ? d.employee
                    : d.manager"
                  :key="i"
                >
                  {{ 2 - i }} 分 · {{ text }}
                </p>
              </td>
              <td>
                <el-select
                  v-if="row.can_self"
                  :model-value="selfScores?.[d.key]"
                  placeholder="选择"
                  @update:model-value="
                    v => {
                      if (!selfScores) selfScores = blank();
                      selfScores[d.key] = v;
                    }
                  "
                  ><el-option
                    v-for="n in [0, 1, 2]"
                    :key="n"
                    :value="n"
                    :label="`${n} 分`" /></el-select
                ><span v-else>{{ selfScores?.[d.key] ?? "—" }}</span>
              </td>
              <td>
                <el-select
                  v-if="row.can_review"
                  :model-value="reviewScores?.[d.key]"
                  placeholder="选择"
                  @update:model-value="
                    v => {
                      if (!reviewScores) reviewScores = blank();
                      reviewScores[d.key] = v;
                    }
                  "
                  ><el-option
                    v-for="n in [0, 1, 2]"
                    :key="n"
                    :value="n"
                    :label="`${n} 分`" /></el-select
                ><span v-else>{{ reviewScores?.[d.key] ?? "—" }}</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="comments">
        <section>
          <h3>自评阐述</h3>
          <el-input
            v-if="row.can_self"
            v-model="selfComment"
            type="textarea"
            :rows="4"
            maxlength="10000"
            placeholder="结合需求编号、交付和流程记录逐项说明评分依据"
          />
          <p v-else>{{ selfComment || "待填写" }}</p>
          <el-button
            v-if="row.can_self"
            type="primary"
            :loading="saving"
            @click="save('self')"
            >保存自评</el-button
          >
        </section>
        <section>
          <h3>{{ row.template === "employee" ? "主管评语" : "经理评语" }}</h3>
          <el-input
            v-if="row.can_review"
            v-model="reviewComment"
            type="textarea"
            :rows="4"
            maxlength="10000"
            placeholder="填写逐项评分依据及改进建议"
          />
          <p v-else>{{ reviewComment || "待填写" }}</p>
          <el-button
            v-if="row.can_review"
            type="primary"
            :loading="saving"
            @click="save('review')"
            >保存上级评分</el-button
          >
        </section>
      </div>
      <el-button
        v-if="row.can_review"
        :disabled="row.score == null"
        :loading="saving"
        @click="save('finalize')"
        >确认本月考核</el-button
      >
      <section v-loading="loading" class="evidence">
        <h3>本月工作依据</h3>
        <el-alert
          v-if="error"
          :title="error"
          type="error"
          :closable="false"
        /><el-button v-if="error" @click="loadEvidence">重试</el-button>
        <template v-if="evidence"
          ><p>{{ evidence.note }}</p>
          <div class="summary">
            <strong>投入 {{ (evidence.minutes / 60).toFixed(1) }} 小时</strong
            ><span>验收完成 {{ evidence.completed.length }} 项</span
            ><span>需求反馈 {{ evidence.feedback.length }} 条</span>
          </div>
          <div v-for="d in evidence.completed" :key="d.id" class="line">
            DW-{{ d.id }} · {{ d.title }}
            <p>
              计划 {{ d.due_date || "未设置" }} · 验收
              {{ formatTime(d.completed_at) }}
            </p>
          </div>
          <div v-for="f in evidence.feedback" :key="f.id" class="line">
            DW-{{ f.demand_id }} · {{ f.author_name }} · {{ f.rating }} / 5 ·
            {{ outcomes[f.outcome!] }}
            <p>{{ f.content }}</p>
          </div>
          <el-collapse
            ><el-collapse-item title="评分留痕" name="history"
              ><div v-for="h in evidence.history" :key="h.id" class="line">
                {{ formatTime(h.created_at) }} · {{ h.author_name }} ·
                {{
                  {
                    create: "建立考核",
                    self: "保存自评",
                    review: "上级评分",
                    finalize: "确认考核"
                  }[h.action]
                }}
                <p>{{ historyText(h.snapshot) }}</p>
              </div></el-collapse-item
            ></el-collapse
          >
        </template>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.review-content {
  color: var(--ink-body);
  font: var(--text-base) var(--font-sans);
}
.summary {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
}
strong,
h3 {
  color: var(--ink-strong);
}
h3 {
  font-size: var(--text-md);
  margin: 0 0 12px;
}
p {
  line-height: 1.7;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  margin: 8px 0;
}
.rubric-wrap {
  overflow-x: auto;
  margin: 20px 0;
}
.rubric {
  border-collapse: collapse;
  width: 100%;
  min-width: 660px;
  th,
  td {
    text-align: left;
    padding: 12px;
    border-bottom: 1px solid var(--line);
  }
  th {
    background: var(--surface-sunken);
  }
  th:first-child {
    width: 96px;
  }
  td:nth-child(n + 3) {
    width: 120px;
  }
  small {
    display: block;
    font-size: var(--text-base);
    color: var(--ink-muted);
  }
}
.comments {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 20px;
  margin-bottom: 20px;
  .el-button {
    margin-top: 12px;
  }
}
.evidence {
  margin-top: 24px;
  border-top: 1px solid var(--line);
  padding-top: 20px;
}
.line {
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}
@media (max-width: 600px) {
  .comments {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
