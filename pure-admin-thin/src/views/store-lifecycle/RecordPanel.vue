<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import {
  getBenefits,
  saveBenefit,
  verifyBenefit,
  getShopEvents,
  getApprovalLinks,
  previewStopApprovalRows,
  linkShopApproval,
  refreshApprovalLink,
  type Benefit,
  type ApprovalDetailTarget,
  type LifecycleEvent,
  type StopApprovalRows,
  type Shop
} from "@/api/store-lifecycle";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import EventDrawer from "./EventDrawer.vue";
import ApprovalDetailDrawer from "./ApprovalDetailDrawer.vue";
import RecordAttachments from "./RecordAttachments.vue";
import StorePicker from "./StorePicker.vue";
import {
  approvalStatusLabel,
  dateText,
  errorText,
  isSourceObservation,
  label,
  payloadFacts,
  sourceObservationLabel,
  sourceObservationTime,
  sourceObservationTitle,
  tone
} from "./shared";
const props = defineProps<{ shop: Shop; mode: "benefits" | "events" }>();
const detailTarget = ref<ApprovalDetailTarget>();
const emit = defineEmits<{ changed: [] }>();
const benefits = ref<Benefit[]>([]);
const benefitTotal = ref(0);
const page = ref(1);
const events = ref<LifecycleEvent[]>([]);
const eventTotal = ref(0);
const eventPageSize = 15;
const links = ref<Awaited<ReturnType<typeof getApprovalLinks>>["items"]>([]);
const loading = ref(false);
const error = ref("");
const linksLoading = ref(false);
const linksError = ref("");
const refreshingLink = ref("");
let sequence = 0;
let linksSequence = 0;
const eventOpen = ref(false);
const action = ref("NURTURE_EVIDENCE");
const targetEvent = ref<LifecycleEvent>();
const benefitOpen = ref(false);
const editing = ref<Benefit>();
const busy = ref(false);
const uploadBusy = ref(false);
const formError = ref("");
const attachments = ref<string[]>([]);
const addingShop = ref("");
const linked = ref<{ id: string; name: string }[]>([]);
const form = reactive({
  name: "",
  scope: "SHOP",
  seller_id: "",
  policy_key: "",
  policy_source: "",
  policy_version: "",
  value_kind: "CREDIT",
  qualification: "PENDING",
  usage_status: "",
  currency: "",
  amount: "",
  used: "",
  remaining: "",
  starts_on: "",
  claim_deadline: "",
  use_deadline: "",
  start_basis: "",
  reason: ""
});
const linkOpen = ref(false);
const linkForm = reactive({
  instance_code: "",
  flow_type: "SHOP_APPLICATION",
  allocation_note: ""
});
const stopRows = ref<StopApprovalRows>();
const selectedRow = ref("");
const readingRows = ref(false);
const stopLink = computed(() => linkForm.flow_type === "SHOP_DISABLE");
let previewSequence = 0;
let expiresAt = 0;
let expiryTimer: ReturnType<typeof setTimeout>;
function clearStopRows() {
  ++previewSequence;
  clearTimeout(expiryTimer);
  expiresAt = 0;
  stopRows.value = undefined;
  selectedRow.value = "";
  readingRows.value = false;
}
function openLink() {
  Object.assign(linkForm, {
    instance_code: "",
    flow_type: "SHOP_APPLICATION",
    allocation_note: ""
  });
  clearStopRows();
  formError.value = "";
  linkOpen.value = true;
}
async function readStopRows() {
  clearStopRows();
  const seq = previewSequence;
  const instanceCode = linkForm.instance_code.trim();
  if (!instanceCode || !stopLink.value) return;
  readingRows.value = true;
  formError.value = "";
  try {
    const result = await previewStopApprovalRows(props.shop.id, instanceCode);
    if (seq !== previewSequence) return;
    if (
      result.platform !== "Amazon" ||
      !result.instance_code ||
      !result.rows.length ||
      result.expires_in <= 0
    ) {
      formError.value = "未找到与本店档案匹配的 Amazon 店铺明细。";
      return;
    }
    stopRows.value = result;
    expiresAt = Date.now() + result.expires_in * 1000;
    expiryTimer = setTimeout(() => {
      clearStopRows();
      formError.value = "明细核验已过期，请重新读取本店明细。";
    }, result.expires_in * 1000);
  } catch (e) {
    if (seq === previewSequence) formError.value = errorText(e);
  } finally {
    if (seq === previewSequence) readingRows.value = false;
  }
}
watch(
  () => [
    linkForm.instance_code,
    linkForm.flow_type,
    props.shop.id,
    linkOpen.value
  ],
  () => {
    clearStopRows();
    formError.value = "";
  }
);
onBeforeUnmount(() => {
  ++sequence;
  ++linksSequence;
  clearStopRows();
});
const canVerify = computed(
  () => props.shop.capabilities?.manage || props.shop.capabilities?.finance
);
const canRegisterShopBenefit = computed(() => props.shop.capabilities?.record);
const benefitSellerId = computed(
  () => props.shop.identity?.seller_id || props.shop.seller_id || ""
);
const canRegisterSharedBenefit = computed(
  () => canVerify.value && !!benefitSellerId.value
);
async function load() {
  const seq = ++sequence;
  loading.value = true;
  error.value = "";
  try {
    if (props.mode === "benefits") {
      const result = await getBenefits(props.shop.id, page.value);
      if (seq === sequence) {
        benefits.value = result.items;
        benefitTotal.value = result.total;
      }
    } else {
      const history = await getShopEvents(props.shop.id, {
        page: page.value,
        size: eventPageSize
      });
      if (seq === sequence) {
        events.value = history.items;
        eventTotal.value = history.total ?? 0;
      }
    }
  } catch (e) {
    if (seq === sequence) {
      error.value = errorText(e);
      benefits.value = [];
      events.value = [];
    }
  } finally {
    if (seq === sequence) loading.value = false;
  }
}
async function loadLinks() {
  const seq = ++linksSequence;
  linksLoading.value = true;
  linksError.value = "";
  try {
    const result = await getApprovalLinks(props.shop.id);
    if (seq === linksSequence) {
      links.value = result.items.filter(item => item.flow_type !== "PAYMENT");
    }
  } catch (e) {
    if (seq === linksSequence) linksError.value = errorText(e);
  } finally {
    if (seq === linksSequence) linksLoading.value = false;
  }
}
function changeEventPage(nextPage: number) {
  if (loading.value || nextPage === page.value) return;
  page.value = nextPage;
  void load();
}
async function refreshLink(id: string) {
  if (refreshingLink.value) return;
  const shopId = props.shop.id;
  refreshingLink.value = id;
  linksError.value = "";
  try {
    await refreshApprovalLink(shopId, id);
    if (props.shop.id === shopId && props.mode === "events") await loadLinks();
  } catch (e) {
    if (props.shop.id === shopId && props.mode === "events")
      linksError.value = errorText(e);
  } finally {
    if (refreshingLink.value === id) refreshingLink.value = "";
  }
}
function openEvent(value = "NURTURE_EVIDENCE", event?: LifecycleEvent) {
  action.value = value;
  targetEvent.value = event;
  eventOpen.value = true;
}
defineExpose({ openBinding: () => openEvent("BIND_IDENTITY") });
function benefit(value?: Benefit) {
  editing.value = value;
  formError.value = "";
  attachments.value = [...(value?.evidence || [])];
  linked.value = [{ id: props.shop.id, name: props.shop.name }];
  addingShop.value = "";
  Object.assign(form, {
    name: value?.name || "",
    scope: value?.scope || (canRegisterShopBenefit.value ? "SHOP" : "SELLER"),
    seller_id: benefitSellerId.value,
    policy_key: "",
    policy_source: value?.policy_source || "",
    policy_version: value?.policy_version || "",
    value_kind: value?.value_kind || "CREDIT",
    qualification: value?.qualification || "PENDING",
    usage_status: value?.usage_status || "",
    currency: value?.currency || "",
    amount: value?.amount ?? "",
    used: value?.used ?? "",
    remaining: value?.remaining ?? "",
    starts_on: value?.starts_on || "",
    claim_deadline: value?.claim_deadline || "",
    use_deadline: value?.use_deadline || "",
    start_basis: value?.start_basis || "",
    reason: ""
  });
  benefitOpen.value = true;
}
async function save() {
  if (busy.value) return;
  formError.value = "";
  if (
    !editing.value &&
    [form.name, form.policy_key, form.policy_source, form.policy_version].some(
      x => !x.trim()
    )
  ) {
    formError.value = "请填写权益名称、政策标识、来源与版本。";
    return;
  }
  if (editing.value && !form.reason.trim()) {
    formError.value = "请填写核验依据。";
    return;
  }
  busy.value = true;
  try {
    if (editing.value) {
      await verifyBenefit(editing.value.id, {
        version: editing.value.version,
        qualification: form.qualification,
        usage_status: form.usage_status || null,
        currency: form.currency || null,
        amount: form.amount === "" ? null : form.amount,
        used: form.used === "" ? null : form.used,
        remaining: form.remaining === "" ? null : form.remaining,
        starts_on: form.starts_on || null,
        claim_deadline: form.claim_deadline || null,
        use_deadline: form.use_deadline || null,
        start_basis: form.start_basis || null,
        reason: form.reason,
        evidence: attachments.value
      });
      benefitOpen.value = false;
    } else {
      const saved = await saveBenefit({
        scope: form.scope,
        profile_ids:
          form.scope === "SHOP" ? [props.shop.id] : linked.value.map(x => x.id),
        seller_id: form.scope === "SELLER" ? form.seller_id : null,
        name: form.name.trim(),
        policy_key: form.policy_key.trim(),
        policy_source: form.policy_source.trim(),
        policy_version: form.policy_version.trim(),
        value_kind: form.value_kind
      });
      if (canVerify.value) benefit(saved);
      else benefitOpen.value = false;
    }
    await load();
    emit("changed");
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
async function saveLink() {
  if (busy.value) return;
  if (!linkForm.instance_code.trim() || !linkForm.allocation_note.trim()) {
    formError.value = "请填写原审批链接或实例编码，以及本店归属依据。";
    return;
  }
  if (stopLink.value && (!selectedRow.value || Date.now() >= expiresAt)) {
    formError.value = "请读取并选择本店对应的有效停用明细。";
    return;
  }
  busy.value = true;
  formError.value = "";
  try {
    await linkShopApproval(props.shop.id, {
      ...linkForm,
      instance_code: stopLink.value
        ? stopRows.value.instance_code
        : linkForm.instance_code.trim(),
      ...(stopLink.value ? { selection_token: selectedRow.value } : {})
    });
    linkOpen.value = false;
    await loadLinks();
    emit("changed");
  } catch (e) {
    if (stopLink.value) clearStopRows();
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
watch(
  [() => props.shop.id, () => props.mode],
  () => {
    ++linksSequence;
    page.value = 1;
    benefits.value = [];
    benefitTotal.value = 0;
    events.value = [];
    eventTotal.value = 0;
    links.value = [];
    linksError.value = "";
    linksLoading.value = false;
    refreshingLink.value = "";
    void load();
    if (props.mode === "events") void loadLinks();
  },
  { immediate: true }
);
</script>
<template>
  <div class="sl-stack">
    <NoticeBar
      v-if="error"
      tone="danger"
      title="记录读取失败"
      :description="error"
      ><template #actions
        ><el-button class="studio-ghost" @click="load()"
          >重新获取</el-button
        ></template
      ></NoticeBar
    >
    <SectionCard
      v-if="mode === 'benefits'"
      title="新卖家优惠台账"
      subtitle="按店铺所在站点核对优惠资格。金额显示「—」表示尚未核实，同一账号共享的优惠只需登记一次。"
      flush
    >
      <template #extra
        ><el-button
          v-if="canRegisterShopBenefit || canRegisterSharedBenefit"
          class="studio-primary"
          @click="benefit()"
          >登记优惠</el-button
        ></template
      >
      <div v-loading="loading" :inert="loading" class="sl-list">
        <details v-for="item in benefits" :key="item.id" class="sl-list-row">
          <summary>
            {{ item.name }} · {{ label(item.qualification) }} ·
            {{ item.scope === "SELLER" ? "账号共享" : "本站权益" }}
          </summary>
          <dl class="sl-facts sl-pad">
            <dt>政策</dt>
            <dd>
              {{ item.policy_source || "来源未登记" }} ·
              {{ item.policy_version }}
            </dd>
            <dt>领取 / 使用截止</dt>
            <dd>
              {{ item.claim_deadline || "待补日期" }} /
              {{ item.use_deadline || "待补日期" }}
            </dd>
            <template v-if="item.shared_details_available"
              ><dt>额度 / 已用 / 剩余</dt>
              <dd>
                {{ item.currency || "币种待核" }} {{ item.amount ?? "—" }} /
                {{ item.used ?? "—" }} / {{ item.remaining ?? "—" }}
              </dd>
              <dt>最近核验</dt>
              <dd>{{ dateText(item.verified_at) }}</dd></template
            ><template v-else
              ><dt>共享金额</dt>
              <dd>仅展示本店适用结论，金额需账号范围授权。</dd></template
            >
          </dl>
          <el-button
            v-if="canVerify && item.shared_details_available"
            class="studio-ghost"
            @click="benefit(item)"
            >核对资格和剩余额度</el-button
          >
        </details>
        <EmptyState
          v-if="!benefits.length && !loading && !error"
          size="compact"
          title="暂无数据"
        />
      </div>
      <template v-if="benefitTotal > 20 && !error" #footer
        ><el-pagination
          v-model:current-page="page"
          :total="benefitTotal"
          :page-size="20"
          :disabled="loading"
          layout="prev, pager, next, total"
          @current-change="load()"
      /></template>
    </SectionCard>
    <template v-else>
      <SectionCard
        title="店铺记录与停用事项"
        subtitle="记录经营事项，跟进停用后的库存和余额。"
        flush
        ><template #extra
          ><el-button
            v-if="
              shop.capabilities?.record ||
              shop.capabilities?.manage ||
              shop.capabilities?.finance
            "
            class="studio-primary"
            @click="
              openEvent(
                !shop.capabilities?.record && !shop.capabilities?.manage
                  ? 'STOP_ITEM'
                  : shop.stage === 'STOPPING' && shop.capabilities?.manage
                    ? 'STOP_CONFIRM'
                    : 'LISTING_CREATED'
              )
            "
            >添加店铺记录</el-button
          ></template
        >
        <div
          v-for="item in shop.stop_items || []"
          :key="item.id"
          class="sl-list-row sl-actions"
        >
          <strong>{{
            {
              INVENTORY: "库存处置",
              FUNDS: "余额处置",
              APPROVAL: "未完审批",
              ARCHIVE: "资料归档"
            }[item.kind] || item.kind
          }}</strong
          ><StatusBadge :tone="tone(item.status)">{{
            label(item.status)
          }}</StatusBadge
          ><span class="sl-muted">截止 {{ item.due_date || "未登记" }}</span
          ><el-button
            v-if="
              shop.capabilities?.record ||
              (item.kind === 'FUNDS' && shop.capabilities?.finance)
            "
            class="studio-ghost"
            @click="openEvent('STOP_ITEM')"
            >更新处置</el-button
          >
        </div>
        <p v-if="!shop.stop_items?.length" class="sl-pad sl-muted">
          暂无数据
        </p></SectionCard
      >
      <SectionCard
        title="已关联飞书审批"
        subtitle="查看与这家店关联的飞书审批。"
        flush
        ><template #extra
          ><el-button
            v-if="shop.capabilities?.manage"
            class="studio-ghost"
            @click="openLink"
            >关联现有审批</el-button
          ></template
        >
        <NoticeBar
          v-if="linksError"
          tone="danger"
          title="审批关联读取失败"
          :description="linksError"
        >
          <template #actions>
            <el-button class="studio-ghost" @click="loadLinks">重试</el-button>
          </template>
        </NoticeBar>
        <p v-else-if="linksLoading && !links.length" class="sl-pad sl-muted" role="status">
          正在读取审批关联…
        </p>
        <div v-for="item in links" :key="item.id" class="sl-list-row">
          <div class="sl-actions">
            <StatusBadge :tone="tone(item.source_quality)">{{
              label(item.source_quality || "UNKNOWN")
            }}</StatusBadge
            ><button
              class="sl-row-action"
              @click="
                detailTarget = {
                  flow: item.flow_type,
                  code: item.instance_code,
                  shopId: shop.id
                }
              "
            >
              查看审批详情</button
            ><el-button
              v-if="
                shop.capabilities?.manage &&
                (item.flow_type !== 'EXPENSE' || shop.capabilities?.finance)
              "
              class="studio-ghost"
              :loading="refreshingLink === item.id"
              :disabled="!!refreshingLink && refreshingLink !== item.id"
              @click="refreshLink(item.id)"
              >同步审批状态</el-button
            >
          </div>
          <p v-if="item.sync_error_message" class="sl-error">
            {{ item.sync_error_message }}
          </p>
          <p
            v-if="item.source_started_at || item.source_finished_at"
            class="sl-muted"
          >
            发起 {{ dateText(item.source_started_at) }} · 结束
            {{ dateText(item.source_finished_at) }}
          </p>
          <strong>{{ item.instance_code }}</strong> · {{ approvalStatusLabel(item.status) }}
          <p v-if="item.selected_row" class="sl-muted">
            {{ item.selected_row.platform }} · 第
            {{ item.selected_row.row_number }} 行 ·
            {{ item.selected_row.site_text }}
          </p>
          <p v-else-if="item.flow_type === 'SHOP_DISABLE'" class="sl-muted">
            历史关联尚无已核验的停用明细行。
          </p>
          <div class="sl-muted">
            {{ item.allocation_note }} · {{ dateText(item.synced_at) }}
          </div>
        </div>
        <p v-if="!links.length && !linksLoading && !linksError" class="sl-pad sl-muted">
          暂无数据
        </p></SectionCard
      >
      <SectionCard
        title="过程事件"
        subtitle="查看经营记录和系统观察，补录和更正均保留原记录"
        flush
      >
        <template v-if="eventTotal" #extra>
          <span class="sl-muted">共 {{ eventTotal }} 条</span>
          <el-pagination
            v-if="eventTotal > eventPageSize"
            :current-page="page"
            :page-size="eventPageSize"
            :pager-count="5"
            :total="eventTotal"
            layout="prev, pager, next"
            aria-label="过程事件分页"
            :disabled="loading"
            @update:current-page="changeEventPage"
          />
        </template>
        <div v-loading="loading" :inert="loading" :aria-busy="loading">
          <details v-for="event in events" :key="event.id" class="sl-list-row">
            <summary>
              <template v-if="isSourceObservation(event)">
                {{ sourceObservationTitle(event) }}
                <template v-if="event.payload?.seller_sku">
                  · {{ event.payload.seller_sku }}
                </template>
                · {{ sourceObservationTime(event) }}
              </template>
              <template v-else>
                {{ event.occurred_date || dateText(event.occurred_at) }} ·
                {{ label(event.type) }} · {{ label(event.evidence_status) }}
              </template>
            </summary>
            <div class="sl-pad">
              <dl class="sl-facts">
                <template v-if="!isSourceObservation(event)">
                  <dt>录入时间</dt>
                  <dd>{{ dateText(event.recorded_at) }}</dd>
                </template>
                <dt>来源</dt>
                <dd>{{ sourceObservationLabel(event) }}</dd>
                <template
                  v-for="fact in payloadFacts(event.payload)"
                  :key="fact.name"
                  ><dt>{{ fact.name }}</dt>
                  <dd>{{ fact.value }}</dd></template
                >
                <template v-if="!isSourceObservation(event)">
                  <dt>更正关联</dt>
                  <dd>{{ event.corrects_id || "非更正记录" }}</dd>
                </template>
              </dl>
              <RecordAttachments
                v-if="event.evidence?.length"
                :model-value="event.evidence"
                object-type="event"
                :object-id="event.id"
                :version="1"
                read-only
              />
              <el-button
                v-if="
                  shop.capabilities?.manage &&
                  !isSourceObservation(event) &&
                  event.evidence_status === 'PENDING' &&
                  [
                    'LISTING_CREATED',
                    'LISTING_OBSERVED',
                    'SHIPMENT_DISPATCHED',
                    'LOGISTICS_SIGNED',
                    'AMAZON_RECEIVED',
                    'INVENTORY_AVAILABLE',
                    'AD_CHANGED'
                  ].includes(event.type)
                "
                class="studio-ghost"
                @click="openEvent('VERIFY_EVENT', event)"
                >核验这条事实</el-button
              ><el-button
                v-if="
                  shop.capabilities?.manage &&
                  !isSourceObservation(event) &&
                  [
                    'LISTING_CREATED',
                    'LISTING_OBSERVED',
                    'SHIPMENT_DISPATCHED',
                    'LOGISTICS_SIGNED',
                    'AMAZON_RECEIVED',
                    'INVENTORY_AVAILABLE',
                    'AD_CHANGED'
                  ].includes(event.type)
                "
                class="studio-ghost"
                @click="openEvent('CORRECT_EVENT', event)"
                >更正并保留原记录</el-button
              >
            </div>
          </details>
          <EmptyState
            v-if="!events.length && !loading && !error"
            size="compact"
            title="暂无数据"
          />
        </div>
      </SectionCard>
      <EventDrawer
        v-model="eventOpen"
        :shop="shop"
        :initial-action="action"
        :initial-event="targetEvent"
        @saved="
          page = 1;
          load();
          emit('changed');
        "
      />
    </template>
    <el-drawer
      v-model="benefitOpen"
      :title="editing ? `核验优惠 · ${editing.name}` : '登记优惠政策'"
      class="studio-drawer"
      size="min(620px, calc(100vw - 24px))"
      append-to-body
      :show-close="!busy"
      ><div class="store-lifecycle sl-stack">
        <el-form label-position="top" :disabled="busy"
          ><template v-if="!editing"
            ><el-form-item label="权益名称" required
              ><el-input v-model="form.name" /></el-form-item
            ><el-form-item label="归属范围"
              ><el-select v-model="form.scope"
                ><el-option
                  v-if="canRegisterShopBenefit"
                  label="本店站点"
                  value="SHOP"
                /><el-option
                  v-if="canRegisterSharedBenefit"
                  label="卖家账号共享"
                  value="SELLER" /></el-select></el-form-item
            ><template v-if="form.scope === 'SELLER'"
              ><el-form-item label="卖家账号ID" required
                ><el-input v-model="form.seller_id" /></el-form-item
              ><el-form-item label="适用店铺"
                ><StorePicker
                  v-model="addingShop"
                  @select="
                    value => {
                      if (!linked.some(x => x.id === value.id))
                        linked.push({ id: value.id, name: value.name });
                    }
                  "
                />
                <div class="sl-actions">
                  <el-tag
                    v-for="item in linked"
                    :key="item.id"
                    closable
                    @close="linked = linked.filter(x => x.id !== item.id)"
                    >{{ item.name }}</el-tag
                  >
                </div></el-form-item
              ></template
            ><el-form-item label="政策唯一标识" required
              ><el-input
                v-model="form.policy_key"
                placeholder="同一政策保留同一标识，防止重复额度" /></el-form-item
            ><el-form-item label="政策来源" required
              ><el-input
                v-model="form.policy_source"
                placeholder="官方链接或卖家后台政策位置" /></el-form-item
            ><el-form-item label="政策版本 / 发布日期" required
              ><el-input v-model="form.policy_version" /></el-form-item
            ><el-form-item label="权益类型"
              ><el-select v-model="form.value_kind"
                ><el-option label="额度抵扣" value="CREDIT" /><el-option
                  label="现金返点"
                  value="CASH_REBATE" /><el-option
                  label="折扣"
                  value="DISCOUNT" /><el-option
                  label="估算（非核实额度）"
                  value="ESTIMATE" /></el-select></el-form-item></template
          ><template v-else
            ><div class="sl-form-grid">
              <el-form-item label="资格结论"
                ><el-select v-model="form.qualification"
                  ><el-option
                    v-for="state in ['PENDING', 'APPLICABLE', 'NOT_APPLICABLE']"
                    :key="state"
                    :value="state"
                    :label="label(state)" /></el-select></el-form-item
              ><el-form-item label="使用状态"
                ><el-select v-model="form.usage_status" clearable
                  ><el-option
                    v-for="state in [
                      'UNCLAIMED',
                      'AVAILABLE',
                      'EXHAUSTED',
                      'EXPIRED'
                    ]"
                    :key="state"
                    :value="state"
                    :label="label(state)" /></el-select></el-form-item
              ><el-form-item label="币种"
                ><el-input
                  v-model="form.currency"
                  maxlength="3" /></el-form-item
              ><el-form-item label="核实额度"
                ><el-input
                  v-model="form.amount"
                  inputmode="decimal"
                  placeholder="未知留空" /></el-form-item
              ><el-form-item label="已使用"
                ><el-input
                  v-model="form.used"
                  inputmode="decimal"
                  placeholder="未知留空" /></el-form-item
              ><el-form-item label="剩余额度"
                ><el-input
                  v-model="form.remaining"
                  inputmode="decimal"
                  placeholder="未知留空" /></el-form-item
              ><el-form-item label="起算日"
                ><el-date-picker
                  v-model="form.starts_on"
                  type="date"
                  value-format="YYYY-MM-DD" /></el-form-item
              ><el-form-item label="领取截止"
                ><el-date-picker
                  v-model="form.claim_deadline"
                  type="date"
                  value-format="YYYY-MM-DD" /></el-form-item
              ><el-form-item label="使用截止"
                ><el-date-picker
                  v-model="form.use_deadline"
                  type="date"
                  value-format="YYYY-MM-DD"
              /></el-form-item>
            </div>
            <el-form-item label="起算依据"
              ><el-input v-model="form.start_basis" /></el-form-item
            ><el-form-item label="本次核验依据" required
              ><el-input
                v-model="form.reason"
                type="textarea"
                maxlength="1000" /></el-form-item
            ><RecordAttachments
              v-model="attachments"
              object-type="benefit"
              :object-id="editing.id"
              :version="editing.version"
              :disabled="busy"
              @busy="uploadBusy = $event" /></template
        ></el-form>
        <p v-if="formError" class="sl-error" role="alert">{{ formError }}</p>
        <p class="sl-muted">
          共享额度只保留一条记录；无完整账号范围权限时不展示共享金额。
        </p>
      </div>
      <template #footer
        ><el-button
          class="studio-ghost"
          :disabled="busy"
          @click="benefitOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :disabled="uploadBusy"
          :loading="busy"
          @click="save"
          >{{ editing ? "保存核验快照" : "保存待核政策" }}</el-button
        ></template
      ></el-drawer
    >
    <el-drawer
      v-model="linkOpen"
      title="关联现有飞书审批"
      class="studio-drawer"
      size="min(520px, calc(100vw - 24px))"
      append-to-body
      :show-close="!busy"
      :close-on-click-modal="!busy"
      :close-on-press-escape="!busy"
      ><div class="store-lifecycle sl-stack">
        <el-form label-position="top" :disabled="busy"
          ><el-form-item label="流程类型"
            ><el-select v-model="linkForm.flow_type"
              ><el-option
                label="店铺需求申请"
                value="SHOP_APPLICATION" /><el-option
                label="店铺停用信息留存申请"
                value="SHOP_DISABLE" /><el-option
                v-if="shop.capabilities?.finance"
                label="费用审批"
                value="EXPENSE" /></el-select></el-form-item
          ><el-form-item label="原审批链接或实例编码" required
            ><el-input
              v-model="linkForm.instance_code"
              maxlength="128"
              placeholder="粘贴飞书分享短链或原审批实例编码"
          /></el-form-item>
          <template v-if="stopLink">
            <p class="sl-muted">
              按「{{ shop.name }}」及其已核验别名查找 Amazon
              明细。请核对原审批的行号和店铺名称。
            </p>
            <el-button
              class="studio-ghost"
              :loading="readingRows"
              :disabled="!linkForm.instance_code.trim() || busy"
              @click="readStopRows"
              >读取本店明细</el-button
            >
            <el-form-item v-if="stopRows" label="匹配的停用明细" required>
              <el-radio-group v-model="selectedRow" aria-label="匹配的停用明细">
                <el-radio
                  v-for="row in stopRows.rows"
                  :key="row.selection_token"
                  :value="row.selection_token"
                  >第 {{ row.row_number }} 行 · {{ row.site_text }}</el-radio
                >
              </el-radio-group>
            </el-form-item>
          </template>
          <el-form-item label="本店归属依据" required
            ><el-input
              v-model="linkForm.allocation_note"
              type="textarea"
              maxlength="500" /></el-form-item></el-form
        ><NoticeBar
          title="关联前由服务端核验原流程"
          description="流程编码未配置或原审批未核实将阻断关联，不手工伪造审批状态。"
          tone="info"
        />
        <p v-if="formError" class="sl-error" role="alert">{{ formError }}</p>
      </div>
      <template #footer
        ><el-button
          class="studio-ghost"
          :disabled="busy"
          @click="linkOpen = false"
          >取消</el-button
        ><el-button
          class="studio-primary"
          :loading="busy"
          :disabled="
            !linkForm.instance_code.trim() ||
            !linkForm.allocation_note.trim() ||
            (stopLink && !selectedRow)
          "
          @click="saveLink"
          >核验并关联</el-button
        ></template
      ></el-drawer
    >
    <ApprovalDetailDrawer
      v-if="detailTarget"
      :target="detailTarget"
      @close="detailTarget = undefined"
    />
  </div>
</template>
