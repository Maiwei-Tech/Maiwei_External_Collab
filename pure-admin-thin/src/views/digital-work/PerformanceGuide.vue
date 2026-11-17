<script setup lang="ts">
import { ref } from "vue";
import { dimensions } from "./review-rubric";

const open = ref(false);
</script>

<template>
  <el-button @click="open = true">绩效评分说明</el-button>
  <el-drawer
    v-model="open"
    title="员工绩效评分说明"
    size="min(960px, 100vw)"
    append-to-body
  >
    <div class="guide">
      <p>按月考核，共五个维度，每项选择 0、1 或 2 分，合计满分 10 分。</p>
      <p>
        <strong>员工月度得分 = 自评总分 × 30% + 主管评分总分 × 70%。</strong>
      </p>
      <p>例如：自评 8 分、主管评分 9 分，月度得分为 8.7 分，得分比例为 87%。</p>
      <div class="rubric-wrap">
        <table aria-label="员工绩效评分标准">
          <thead>
            <tr>
              <th>评价维度</th>
              <th>2 分</th>
              <th>1 分</th>
              <th>0 分</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="d in dimensions" :key="d.key">
              <th scope="row">{{ d.label }}</th>
              <td v-for="(text, i) in d.employee" :key="i">{{ text }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <h3>评分依据与确认</h3>
      <p>
        结合本月任务、排期与实际节点、工时流水、开发文档、交接沟通及需求人反馈逐项评价。任务量和工时用于说明工作投入，不直接自动换算成评分；未登记工时不代表没有投入。
      </p>
      <p>
        月度评分在飞书执行。员工填写五项自评及自评阐述，指定主管填写五项评分及评语。双方填写完整后计算总分，主管确认后锁定，评分过程保留变更记录。未填写的评分显示待评分，不按
        0 分处理。
      </p>
      <p>
        <strong
          >特殊情况兜底：如发生重大错误或其他特殊情况，绩效由主管全权评审，并记录评审原因与依据。</strong
        >
      </p>
      <h3>评优与提成参考</h3>
      <p>
        月度得分比例 = 月度得分 ÷
        10。绩效评分与任务、工时、交付质量记录共同作为后续评优及提成分配的基础；具体金额和分配系数按公司确认的方案执行，工作台当前不自动计算提成金额。
      </p>
    </div>
  </el-drawer>
</template>

<style scoped lang="scss">
.guide {
  font: var(--text-base) var(--font-sans);
  color: var(--ink-body);
  line-height: 1.7;
  overflow-wrap: anywhere;
}
p {
  margin: 0 0 12px;
}
h3 {
  margin: 20px 0 8px;
  font-size: var(--text-md);
}
h3,
strong {
  color: var(--ink-strong);
}
.rubric-wrap {
  overflow-x: auto;
  margin: 20px 0;
}
table {
  width: 100%;
  min-width: 640px;
  border-collapse: collapse;
}
th,
td {
  padding: 12px;
  text-align: left;
  border-bottom: 1px solid var(--line);
}
th {
  color: var(--ink-strong);
  background: var(--surface-sunken);
}
th:first-child {
  min-width: 96px;
}
</style>
