<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  getMyStoreApprovals,
  getStoreApprovalForms,
  type ApprovalFlow,
  type ApprovalDetailTarget,
  type MyStoreApproval,
  type PortalFormFlow,
  type StoreApprovalForm
} from "@/api/store-lifecycle";
import SectionCard from "@/components/portal/SectionCard.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import ApprovalDetailDrawer from "./ApprovalDetailDrawer.vue";
import PortalApprovalDrawer from "./PortalApprovalDrawer.vue";
import {
  approvalFormUrl,
  approvalStatusLabel,
  approvalTime,
  errorText,
  tone
} from "./shared";

const props = defineProps<{
  flow?: string;
  fixedFlow?: ApprovalFlow;
  shopId?: string;
  hideHistory?: boolean;
}>();
const emit = defineEmits<{
  select: [type: ApprovalFlow];
  topup: [];
  submitted: [];
}>();
const flows: { value: ApprovalFlow; label: string }[] = [
  { value: "SHOP_APPLICATION", label: "店铺需求" },
  { value: "SHOP_DISABLE", label: "店铺停用" },
  { value: "EXPENSE", label: "信用卡充值" },
  { value: "PAYMENT", label: "付款申请" }
];
const selected = computed<ApprovalFlow>(
  () =>
    props.fixedFlow ||
    flows.find(x => x.value === props.flow)?.value ||
    "SHOP_APPLICATION"
);
const forms = ref<StoreApprovalForm[]>([]);
const current = computed(() =>
  forms.value.find(x => x.type === selected.value)
);
const catalogError = ref("");
const catalogLoading = ref(false);
const rows = ref<MyStoreApproval[]>([]);
const next = ref<string | null>();
const busy = ref(false);
const error = ref("");
const detail = ref<ApprovalDetailTarget>();
const newForm = ref<PortalFormFlow>();
let request = 0;
let pendingReturn = false;
async function loadForms() {
  catalogLoading.value = true;
  catalogError.value = "";
  try {
    forms.value = (await getStoreApprovalForms()).items;
  } catch (e) {
    forms.value = [];
    catalogError.value = errorText(e);
  } finally {
    catalogLoading.value = false;
  }
}
async function load(append = false) {
  if (props.hideHistory) return;
  const seq = ++request;
  const form = current.value;
  const token = append ? next.value : undefined;
  if (!append) {
    rows.value = [];
    next.value = null;
  }
  error.value = "";
  if (!form) {
    busy.value = false;
    return;
  }
  busy.value = true;
  try {
    const result = await getMyStoreApprovals(form.type, token || undefined);
    if (seq !== request) return;
    const unique = new Map(rows.value.map(x => [x.instance_code, x]));
    for (const row of result.items) unique.set(row.instance_code, row);
    rows.value = [...unique.values()];
    next.value = result.next && result.next !== token ? result.next : null;
  } catch (e) {
    if (seq === request) error.value = errorText(e);
  } finally {
    if (seq === request) busy.value = false;
  }
}
watch(current, () => {
  detail.value = undefined;
  newForm.value = undefined;
  pendingReturn = false;
  load();
});
function openedFeishu() {
  pendingReturn = true;
}
function onReturn() {
  if (pendingReturn && !document.hidden) {
    pendingReturn = false;
    load();
  }
}
onMounted(() => {
  loadForms();
  window.addEventListener("focus", onReturn);
  document.addEventListener("visibilitychange", onReturn);
});
onBeforeUnmount(() => {
  ++request;
  window.removeEventListener("focus", onReturn);
  document.removeEventListener("visibilitychange", onReturn);
});
</script>
<template>
  <div :class="hideHistory ? '' : 'sl-stack'">
    <component :is="hideHistory ? 'div' : SectionCard" :title="hideHistory ? undefined : '发起审批'">
      <SegmentedControl
        v-if="!fixedFlow"
        :model-value="selected"
        :options="flows"
        aria-label="选择审批流程"
        @update:model-value="value => emit('select', value as ApprovalFlow)"
      />
      <NoticeBar
        v-if="catalogError"
        title="审批流程读取失败"
        :description="catalogError"
        tone="warning"
      >
        <template #actions
          ><el-button class="studio-ghost" @click="loadForms"
            >重试</el-button
          ></template
        >
      </NoticeBar>
      <p v-else-if="catalogLoading" role="status">正在读取审批流程…</p>
      <template v-else-if="current">
        <p v-if="!hideHistory">
          <strong>{{ current.name }}</strong>
        </p>
        <div class="sl-actions">
          <el-button
            v-if="
              selected === 'SHOP_APPLICATION' ||
              selected === 'SHOP_DISABLE' ||
              selected === 'PAYMENT'
            "
            class="studio-primary"
            @click="newForm = selected"
            >{{ hideHistory ? "新建付款申请" : "在门户填写申请" }}</el-button
          >
          <el-button
            v-if="selected === 'EXPENSE'"
            class="studio-primary"
            @click="emit('topup')"
            >在门户填写充值申请</el-button
          >
          <el-button
            v-if="approvalFormUrl(current.definition_id)"
            tag="a"
            class="studio-ghost"
            :href="approvalFormUrl(current.definition_id)"
            target="_blank"
            rel="noopener noreferrer"
            @click="openedFeishu"
            >{{ hideHistory ? "去飞书填写" : `在飞书填写${flows.find(x => x.value === selected)?.label || ''}` }}</el-button
          >
        </div>
        <p v-if="selected === 'PAYMENT' && !hideHistory" class="sl-muted">
          新申请使用「付款申请-运营专用」，可填写多行业务明细。提交后在下方查看内容和审批进度。
        </p>
      </template>
      <p v-else class="sl-muted">此流程尚未开通，请联系店铺管理员。</p>
    </component>
    <SectionCard
      v-if="current && !hideHistory"
      title="我发起的审批"
      :subtitle="
        selected === 'PAYMENT'
          ? '你本人近 30 天发起的新旧付款申请都在这里，按飞书账号查询。'
          : '当前流程下，你本人近 30 天发起的申请，按飞书账号查询。'
      "
      flush
    >
      <template #extra>
        <el-button class="studio-ghost" :disabled="busy" @click="load()"
          >刷新记录</el-button
        ></template
      >
      <NoticeBar
        v-if="error"
        title="暂时无法读取审批记录"
        :description="error"
        tone="warning"
      >
        <template #actions
          ><el-button
            class="studio-ghost"
            @click="load(!!rows.length && !!next)"
            >重新读取</el-button
          ></template
        >
      </NoticeBar>
      <div v-loading="busy" :inert="busy">
        <div
          v-for="item in rows"
          :key="item.instance_code"
          class="sl-list-row sl-actions"
        >
          <strong>{{
            item.serial
              ? `审批编号 ${item.serial}`
              : selected === "PAYMENT"
                ? "付款申请"
                : current.name
          }}</strong>
          <span
            v-if="selected === 'PAYMENT' && item.approval_name"
            class="sl-muted"
          >
            来源：{{ item.approval_name }}
          </span>
          <StatusBadge :tone="tone(item.status)">{{
            approvalStatusLabel(item.status)
          }}</StatusBadge>
          <span class="sl-muted"
            >发起于 {{ approvalTime(item.started_at) }}</span
          >
          <button
            class="sl-row-action"
            @click="detail = { flow: current.type, code: item.instance_code }"
          >
            查看审批详情
          </button>
        </div>
        <p v-if="!rows.length && !error" class="sl-empty">
          {{
            busy
              ? "正在读取申请…"
              : next
                ? "当前批次暂无匹配记录，可继续加载"
                : "暂无数据"
          }}
        </p>
      </div>
      <template v-if="next" #footer
        ><el-button class="studio-ghost" :disabled="busy" @click="load(true)"
          >加载更多申请</el-button
        ></template
      >
    </SectionCard>
    <ApprovalDetailDrawer
      v-if="detail"
      :target="detail"
      @close="detail = undefined"
    />
    <PortalApprovalDrawer
      v-if="newForm && current"
      :flow="newForm"
      :shop-id="shopId"
      :name="current.name"
      @close="newForm = undefined"
      @submitted="
        emit('submitted');
        load();
      "
    />
  </div>
</template>
