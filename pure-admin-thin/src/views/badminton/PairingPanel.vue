<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessageBox } from "element-plus";
import {
  coordinatePairing,
  getTournament,
  pairRemaining,
  type Player,
  type Tournament
} from "@/api/badminton";
import { errorMessage } from "./logic";

const props = defineProps<{ data: Tournament; disabled: boolean }>();
const emit = defineEmits<{ updated: [Tournament]; busy: [boolean] }>();
const pending = ref(false);
const error = ref("");
const status = computed(() => props.data.pairing);
const complete = computed(() => status.value?.state === "completed");
const excluded = (id: number) => status.value?.exclusions?.[String(id)];

async function run(operation: () => Promise<Tournament>) {
  error.value = "";
  try {
    emit("updated", await operation());
  } catch (e) {
    error.value = errorMessage(e);
    try {
      emit("updated", await getTournament());
    } catch {
      /* Keep the original error. */
    }
  }
}
async function pair() {
  if (props.disabled || pending.value || props.data.version === undefined)
    return;
  const version = props.data.version;
  pending.value = true;
  emit("busy", true);
  try {
    await ElMessageBox.confirm(
      "保留所有已报名队伍和工作人员，只补配未报名员工。男生与女生随机组成混双，剩余女生随机组成女双；人数不齐先协调，不生成部分结果。完成后搭档固定，对手另行抽签。",
      "确认随机补配",
      { confirmButtonText: "确认补配", cancelButtonText: "返回" }
    );
    await run(() => pairRemaining(version));
  } catch {
    /* Dialog dismissed. */
  } finally {
    pending.value = false;
    emit("busy", false);
  }
}
async function coordinate(player: Player) {
  if (props.disabled || pending.value || props.data.version === undefined)
    return;
  const version = props.data.version;
  const participating = !!excluded(player.id);
  pending.value = true;
  emit("busy", true);
  try {
    const { value } = await ElMessageBox.prompt(
      `请先与 ${player.name} 沟通，填写${participating ? "恢复参与" : "本次不参赛"}的原因。不会修改已报名队伍或工作人员。`,
      participating ? "恢复待配对" : "登记协调结果",
      {
        inputValidator: v =>
          (!!v?.trim() && v.trim().length <= 300) ||
          "请填写 1 至 300 字的协调原因",
        confirmButtonText: "确认登记",
        cancelButtonText: "返回"
      }
    );
    await run(() =>
      coordinatePairing(player.id, version, participating, value)
    );
  } catch {
    /* Dialog dismissed. */
  } finally {
    pending.value = false;
    emit("busy", false);
  }
}
</script>

<template>
  <section
    v-if="status?.state !== 'legacy_draw'"
    class="pairing-panel"
    aria-label="截止后补配搭档"
  >
    <header>
      <h3>截止后补配搭档</h3>
      <el-tag :type="complete ? 'success' : 'warning'">
        {{
          complete
            ? "已完成"
            : status?.state === "needs_coordination"
              ? "待管理员协调"
              : "等待系统处理"
        }}
      </el-tag>
      <el-button
        v-if="data.can_manage && !complete"
        :disabled="disabled || pending"
        @click="pair"
      >
        {{
          status?.state === "needs_coordination"
            ? "确认名单并随机补配"
            : "核对名单并补配"
        }}
      </el-button>
    </header>
    <p v-if="complete">
      已新增
      {{ status?.team_ids.length }}
      支随机队伍，原有队伍保持不变。对手由管理员统一抽签公布。
    </p>
    <p v-else-if="status?.state === 'pending'">
      报名已截止，系统将补配尚未报名任何项目的在职员工，已报名后勤、小裁判的员工不参与补配。
    </p>
    <p v-else>
      待配对：男生 {{ status?.men }} 人、女生
      {{ status?.women }} 人。人数协调齐后统一随机配对，不提前抽签对手。
    </p>
    <el-alert
      v-for="issue in status?.issues"
      :key="issue"
      :title="issue"
      type="warning"
      :closable="false"
    />
    <el-alert v-if="error" :title="error" type="error" :closable="false" />
    <el-collapse
      v-if="data.can_manage && status?.candidates?.length && !complete"
    >
      <el-collapse-item title="待配对名单与协调记录" name="roster">
        <el-table :data="status.candidates" row-key="id" max-height="480">
          <el-table-column prop="name" label="员工" min-width="120" />
          <el-table-column label="性别" width="70"
            ><template #default="{ row }">{{
              row.sex === "male" ? "男" : "女"
            }}</template></el-table-column
          >
          <el-table-column label="参与状态" min-width="120"
            ><template #default="{ row }">{{
              excluded(row.id) ? "已协调不参赛" : "待随机配对"
            }}</template></el-table-column
          >
          <el-table-column label="协调原因" min-width="200"
            ><template #default="{ row }">{{
              excluded(row.id)?.reason || "-"
            }}</template></el-table-column
          >
          <el-table-column label="操作" width="130"
            ><template #default="{ row }"
              ><el-button
                link
                type="primary"
                :disabled="disabled || pending"
                @click="coordinate(row)"
                >{{ excluded(row.id) ? "恢复参与" : "登记不参赛" }}</el-button
              ></template
            ></el-table-column
          >
        </el-table>
      </el-collapse-item>
    </el-collapse>
  </section>
</template>

<style scoped>
.pairing-panel {
  padding: 20px 0;
  border-bottom: 1px solid var(--line);
  color: var(--ink-body);
  font-size: var(--text-base);
}
header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}
h3 {
  margin: 0;
  color: var(--ink-strong);
  font-size: var(--text-lg);
}
p {
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.el-alert {
  margin: 12px 0;
}
</style>
