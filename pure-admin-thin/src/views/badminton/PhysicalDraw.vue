<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessageBox } from "element-plus";
import { publishPhysicalDraw, type Tournament } from "@/api/badminton";
import { assignmentProblem, drawSlots } from "./group-stage";
import { errorMessage } from "./logic";

const props = defineProps<{
  data: Tournament;
  disabled: boolean;
  deadlinePassed: boolean;
}>();
const emit = defineEmits<{
  updated: [Tournament];
  editing: [boolean];
  refresh: [];
}>();
const slots = reactive<Record<number, string>>({});
const pending = ref(false);
const error = ref("");
const assignments = computed(() =>
  (props.data.teams ?? []).map(t => ({
    team_id: t.id,
    slot: slots[t.id] ?? ""
  }))
);
const problem = computed(() =>
  assignmentProblem(props.data.teams ?? [], assignments.value)
);
const canPublish = computed(
  () =>
    props.data.can_manage &&
    !props.data.draw_locked &&
    props.deadlinePassed &&
    props.data.pairing?.state === "completed"
);
watch(
  () => Object.values(slots).some(Boolean) || pending.value,
  value => emit("editing", value)
);
async function publish() {
  if (problem.value || !canPublish.value || props.disabled || pending.value)
    return;
  pending.value = true;
  error.value = "";
  try {
    await ElMessageBox.confirm(
      "已与现场登记表逐队核对？将按下表队号发布小组赛及固定八强晋级路径，不会再随机抽签。发布后不能重抽。",
      "发布现场抽签结果",
      { confirmButtonText: "确认发布", cancelButtonText: "返回核对" }
    );
    try {
      emit(
        "updated",
        await publishPhysicalDraw(props.data.version!, assignments.value)
      );
      emit("editing", false);
    } catch (e) {
      error.value = errorMessage(e);
      emit("refresh");
    }
  } catch {
    /* Confirmation dismissed. */
  } finally {
    pending.value = false;
  }
}
</script>

<template>
  <section class="physical-draw">
    <h3>现场抽签登记</h3>
    <template v-if="!data.draw_locked">
      <p>
        混双一个箱：A1–D3；女双另一个箱：E1–J3，每组 3 个球，全场 30
        个队号不重复。球上只写队号，如
        A1、E1，无需写项目中文。每队一位代表抽一个球、不放回，抽到的就是本队固定队号。
      </p>
      <p>
        <strong>A1 表示 A 组 1 号队，不是 A 组第一名。</strong
        >两名队员贴相同的“女双 E1 / 姓名”标签；晋级后继续使用原队号。
      </p>
    </template>
    <p v-else>
      已发布签表沿用原队号，不重新编号。请按“小组赛与淘汰赛”中的实际队号核对；旧签表不同项目重号时，须带项目名称识别。
    </p>
    <el-alert
      v-if="!data.draw_locked && !canPublish"
      title="截止报名并完成搭档补配后，管理员可以登记并发布现场签位。"
      type="info"
      :closable="false"
    />
    <el-alert
      v-if="data.draw_locked"
      title="签位已发布，请在“小组赛与淘汰赛”核对队号与对阵。"
      type="success"
      :closable="false"
    />
    <template v-else-if="data.can_manage">
      <el-alert v-if="error" :title="error" type="error" :closable="false" />
      <div
        v-for="category in ['women', 'mixed'] as const"
        :key="category"
        class="draw-category"
      >
        <h4>
          {{ category === "women" ? "女双 · 18 支队伍" : "混双 · 12 支队伍" }}
        </h4>
        <el-table
          :data="(data.teams ?? []).filter(t => t.category === category)"
          row-key="id"
        >
          <el-table-column prop="id" label="报名编号" width="100" />
          <el-table-column label="两名队员" min-width="210"
            ><template #default="{ row }">{{
              row.members.map(m => m.name).join(" / ")
            }}</template></el-table-column
          >
          <el-table-column label="现场抽到的队号" width="210"
            ><template #default="{ row }">
              <el-select
                v-model="slots[row.id]"
                :disabled="disabled || pending || !canPublish"
                clearable
                :aria-label="`队伍 ${row.id} 的现场队号`"
                placeholder="按抽签结果登记"
              >
                <el-option
                  v-for="slot in drawSlots(category)"
                  :key="slot"
                  :label="slot"
                  :value="slot"
                  :disabled="
                    assignments.some(
                      a => a.team_id !== row.id && a.slot === slot
                    )
                  "
                />
              </el-select> </template
          ></el-table-column>
        </el-table>
      </div>
      <p class="draw-validation">
        {{ problem || "30 支队伍的队号完整且无重复，请由另一位工作人员复核。" }}
      </p>
      <el-button
        type="primary"
        :loading="pending"
        :disabled="!!problem || !canPublish || disabled"
        @click="publish"
        >核对并发布现场抽签</el-button
      >
    </template>
  </section>
</template>

<style scoped>
.physical-draw {
  font-size: var(--text-base);
  color: var(--ink-strong);
}
p {
  margin-block: 12px !important;
  line-height: 1.8;
}
.draw-category {
  margin-block: 24px;
}
h4 {
  margin-bottom: 12px !important;
  font-size: var(--text-base);
}
.draw-validation {
  color: var(--ink-muted);
}
</style>
