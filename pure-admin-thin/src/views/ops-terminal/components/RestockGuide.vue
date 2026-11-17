<script setup lang="ts">
import { ref } from "vue";

const open = ref(false);
const mode = ref("jingpu");
</script>

<template>
  <el-button class="studio-ghost" @click="open = true">备货说明</el-button>
  <el-dialog
    v-model="open"
    title="备货说明"
    width="min(860px, 94vw)"
    append-to-body
  >
    <div class="restock-guide">
      <p class="boundary">
        备货看两件事：货够不够卖，下一批货能不能在卖完前接上。
      </p>
      <section>
        <h3>每天回答三个问题</h3>
        <dl class="decision-steps">
          <dt>1. 采购：要提前买多少？</dt>
          <dd>
            用预计销量算未来需求，扣除能按时接上的已有货。仍有缺口，就核对采购量和交期；从预计缺货日倒推采购、仓库处理、运输与上架所需时间。
          </dd>
          <dt>2. 发货：现有货什么时候发？</dt>
          <dd>
            先核对本地可分配现货和已发在途，再看数量、渠道及最晚发货日。采购建议为0，仍可能需要发本地货或催已有货。
          </dd>
          <dt>3. 未来库存：下一批能接上吗？</dt>
          <dd>
            每天扣去预计销量，只在预计可售日加上对应批次的货。找最早接不上的日期，也留意到货后积压；日期待核时，先查采购物流。
          </dd>
        </dl>
        <p>
          当前数量来自备货快照；逐批预计可售时间尚未齐全，具体缺口日和最晚行动日仍需核对。
        </p>
      </section>
      <section>
        <h3>用一个例子自查</h3>
        <p>教学示例：FBA可售30件，每天卖3件；本地有100件，发出到可售需15天。</p>
        <details class="guide-fold">
          <summary>现在发货，能接上吗？展开看思路</summary>
          <p>
            30 ÷
            3＝约10天可售；现在发出的货约15天后可售。若没有其他到货，中间可能缺约5天。先查已有在途的预计可售日，再核对是否有更快渠道。
          </p>
        </details>
        <details class="guide-fold">
          <summary>本地有100件，就一定不用采购吗？</summary>
          <p>
            还不能确定。先把本地货和在途按可售日期排好，再看后续需求与新采购的完整交期。先发本地现货、同时采购下一轮货，可以并行。
          </p>
        </details>
        <p>以上数字只帮助理解，不作为任何商品的销量、时效或采购参数。</p>
      </section>
      <section>
        <h3>把判断落实到一件事</h3>
        <p>
          看列表结论 → 查询采购物流、核对待核项 → 办理采购、发货或跟进已有单据 →
          记录判断与下次复查时间。
        </p>
        <p>
          记录时用自己的话说清：“因为什么，我准备做什么，还要核对什么。”复查时看实际到货、销量和剩余库存是否符合当时判断。
        </p>
      </section>
      <details class="guide-fold source-rules">
        <summary>数据来源与计算口径</summary>
        <el-tabs v-model="mode">
          <el-tab-pane label="精铺 · 正式备货建议" name="jingpu">
            <p>
              读取由NAS正式备货表采集的当日独立正式快照，按授权店铺、运营、ASIN、Seller
              SKU及本地SKU精确匹配。新增采购采用正式快照的最终渠道建议；本地现货发货单列，不重复计入采购。
            </p>
            <p>
              身份重复、数量不完整或渠道合计冲突时待核验；缺少当日快照不回退旧观察版或历史日期。最终采购0但原始需求大于0时，按原因提示需求待核，不能据此判断无需备货。
            </p>
          </el-tab-pane>
          <el-tab-pane label="铺货 · 日常备货" name="puhuo">
            <p>
              读取当日系统备货快照中的销量、库存、采购与发货建议。销量窗口、安全系数、等级与渠道规则以该条建议依据为准；不同站点和店型不能统一套用固定天数。
            </p>
            <p>
              缺少执行建议时显示待核，不把旧建议数量直接当作采购或发货指令；利润、库存归属、已提计划和MOQ仍需执行前核对。
            </p>
          </el-tab-pane>
        </el-tabs>
        <p>
          即时可售覆盖＝FBA可售 ÷
          当日建议采用的日销，不含预留；预留单列。原含预留覆盖仅作对照。日销未知或非正时，覆盖保持待核。
        </p>
        <p>
          已提计划是过程占用，未发计划不是已发在途；采购中、签收待入库、本地仓和运输中的同一批货不能重复相加。物流到达日也不等于FBA可售日。
        </p>
        <p>
          “—／待核”表示未知，不能按0处理。核对店铺、商品身份、快照日期及实际库存后，在对应业务系统办理；保存内部判断不会自动采购或发货。
        </p>
      </details>
    </div>
  </el-dialog>
</template>

<style scoped>
.restock-guide {
  color: var(--ink-strong);
  font-size: var(--el-font-size-medium);
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.boundary {
  padding-bottom: 12px;
  border-bottom: 1px solid var(--line);
}
section + section {
  border-top: 1px solid var(--line);
  margin-top: 16px;
  padding-top: 12px;
}
h3 {
  font-size: inherit;
  font-weight: 600;
  margin: 8px 0;
}
p {
  margin: 8px 0;
}
.decision-steps {
  margin: 8px 0;
}
dt {
  font-weight: 600;
}
dd {
  margin: 4px 0 12px;
}
.guide-fold {
  padding: 12px 0;
  border-top: 1px solid var(--line);
}
.guide-fold summary {
  font-weight: 600;
  cursor: pointer;
}
.guide-fold summary:focus-visible {
  outline: 2px solid var(--brand-600);
  outline-offset: 4px;
}
.source-rules {
  margin-top: 16px;
}
.restock-guide :deep(.el-tabs__item) {
  font-size: inherit;
  color: var(--ink-strong);
}
.restock-guide :deep(.el-tabs__item.is-active) {
  color: var(--brand-ink);
}
</style>
