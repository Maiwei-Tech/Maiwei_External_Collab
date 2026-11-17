<script setup lang="ts">
import { watch } from "vue";
import type { Meta } from "@/api/digital-work";
import { membersForOwner, type DevelopmentPlan } from "./developmentAssignment";
const props = defineProps<{ meta: Meta }>();
const owner = defineModel<number | null>("ownerId", { required: true });
const mode = defineModel<DevelopmentPlan["development_mode"]>(
  "developmentMode",
  { required: true }
);
const members = defineModel<DevelopmentPlan["developers"]>("developers", {
  required: true
});
watch(
  [owner, mode],
  ([uid, kind], previous) => {
    members.value = membersForOwner(members.value, uid, kind, previous?.[0]);
  },
  { immediate: true }
);
</script>
<template>
  <el-form-item label="开发方式" required>
    <el-radio-group v-model="mode">
      <el-radio-button value="single">单人开发</el-radio-button>
      <el-radio-button value="multiple">多人开发</el-radio-button>
    </el-radio-group>
  </el-form-item>
  <el-form-item
    :label="mode === 'multiple' ? '开发主负责人' : '开发人'"
    required
  >
    <el-select v-model="owner" filterable placeholder="选择数字化部门开发人">
      <el-option
        v-for="p in props.meta.developers || []"
        :key="p.id"
        :label="p.name"
        :value="p.id"
      />
    </el-select>
  </el-form-item>
  <p v-if="mode === 'multiple'" class="assignment-hint">
    逐人明确承担内容；由主负责人统一开工、汇总进度并提交验收。协作人员收到各自分工待办，完成后交主负责人汇总；整体只验收一次。
  </p>
  <div v-for="(member, index) in members" :key="index" class="member-fields">
    <el-form-item v-if="member.user_id !== owner" label="协作开发人" required>
      <el-select
        v-model="member.user_id"
        filterable
        placeholder="选择协作开发人"
      >
        <el-option
          v-for="p in props.meta.developers || []"
          :key="p.id"
          :label="p.name"
          :value="p.id"
          :disabled="members.some((m, i) => i !== index && m.user_id === p.id)"
        />
      </el-select>
    </el-form-item>
    <el-form-item
      :label="`${member.user_id === owner ? (mode === 'multiple' ? '主负责人' : '开发人') : '协作开发人'}承担的业务内容`"
      :required="mode === 'multiple'"
    >
      <el-input
        v-model="member.responsibility"
        type="textarea"
        :rows="2"
        maxlength="2000"
        placeholder="例如：负责数据接口、商品映射及接口联调"
      />
    </el-form-item>
    <el-button
      v-if="member.user_id !== owner"
      link
      type="danger"
      @click="members.splice(index, 1)"
      >移除此协作人</el-button
    >
  </div>
  <el-button
    v-if="mode === 'multiple'"
    :disabled="members.length >= 10 || !owner"
    @click="members.push({ user_id: null, responsibility: '' })"
    >添加协作开发人</el-button
  >
</template>
<style scoped>
.assignment-hint {
  color: var(--ink-muted);
  font-size: var(--text-base);
}
.member-fields {
  border-top: 1px solid var(--line-strong);
  padding-top: 16px;
  margin-top: 16px;
}
</style>
