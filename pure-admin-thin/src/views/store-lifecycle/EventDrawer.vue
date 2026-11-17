<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import {
  previewShopEvent,
  saveShopEvent,
  getOwnerCandidates,
  getStoreCandidates,
  getShopEvents,
  type LifecycleEvent,
  type EventInput,
  type EventPreview,
  type Shop
} from "@/api/store-lifecycle";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import RecordAttachments from "./RecordAttachments.vue";
import { errorText, isSourceObservation, label, payloadFacts } from "./shared";
const props = defineProps<{
  shop: Shop;
  initialAction?: string;
  initialEvent?: LifecycleEvent;
}>();
const emit = defineEmits<{ saved: [] }>();
const open = defineModel<boolean>({ default: false });
const actions = [
  ["NURTURE_EVIDENCE", "登记养店候选证据"],
  ["LISTING_CREATED", "登记新建链接事实"],
  ["SHIPMENT_DISPATCHED", "登记实际发出"],
  ["LOGISTICS_SIGNED", "登记物流签收"],
  ["AMAZON_RECEIVED", "登记Amazon接收"],
  ["INVENTORY_AVAILABLE", "登记可售事实"],
  ["AD_CHANGED", "登记广告调整"],
  ["OPEN_CONFIRMED", "确认实际开通"],
  ["HANDOVER", "确认交接"],
  ["START_NURTURE", "确认新店并开始养店"],
  ["FIRST_SHIPMENT", "核验首次实际发货"],
  ["IMPORT_OLD", "核验老店现状"],
  ["STOP_REQUEST", "登记停用事项"],
  ["STOP_CONFIRM", "确认已停用"],
  ["STOP_ITEM", "更新停用处置项"],
  ["RESTORE", "恢复经营"],
  ["RENAME", "店铺更名"],
  ["OWNER_CHANGE", "负责人交接"],
  ["BIND_IDENTITY", "绑定正式店铺"],
  ["ACCOUNT_STATUS", "核验账号状态"],
  ["VERIFY_EVENT", "核验经营事件"],
  ["CORRECT_EVENT", "更正经营事件（保留原记录）"],
  ["CORRECT_FIRST_SHIPMENT", "更正首次发货日期"]
].map(([value, name]) => ({ value, name }));
const candidateActions = [
  "NURTURE_EVIDENCE",
  "LISTING_CREATED",
  "SHIPMENT_DISPATCHED",
  "LOGISTICS_SIGNED",
  "AMAZON_RECEIVED",
  "INVENTORY_AVAILABLE",
  "AD_CHANGED"
];
const available = computed(() =>
  actions.filter(
    x =>
      (props.shop.capabilities?.manage ||
        (x.value === "STOP_ITEM" && props.shop.capabilities?.finance) ||
        ((candidateActions.includes(x.value) || x.value === "STOP_ITEM") &&
          props.shop.capabilities?.record)) &&
      (x.value !== "AD_CHANGED" || props.shop.capabilities?.ads)
  )
);
const form = reactive({
  action: "NURTURE_EVIDENCE",
  date: "",
  reason: "",
  seller_sku: "",
  parent_status: "UNKNOWN",
  creation_status: "UNKNOWN",
  source_event_ref: "",
  first_shipment_confirmed: false,
  shipment_id: "",
  dispatch_batch_id: "",
  quantity: "",
  owner_user_id: "",
  portal_store_id: "",
  name: "",
  item_id: "",
  title: "",
  status: "PENDING",
  due_date: "",
  event_id: "",
  account_status: "UNVERIFIED",
  ad_object_id: "",
  before: "",
  after: "",
  source_timezone: "",
  sid: "",
  seller_id: "",
  marketplace_id: "",
  currency: "",
  new_shop_confirmed: false,
  resume_nurture: false,
  gap_reason: "",
  import_stage: "OPERATING"
});
const owners = ref<{ id: number; name: string }[]>([]);
const shipmentSources = ref<LifecycleEvent[]>([]);
function selectShipmentSource(id: string) {
  const row = shipmentSources.value.find(item => item.id === id);
  if (!row) return;
  form.shipment_id = String(row.payload?.shipment_id || "");
  form.dispatch_batch_id = String(row.payload?.dispatch_batch_id || "");
  form.quantity = row.quantity == null ? "" : String(row.quantity);
  // Only an actual instant or a verified Beijing business date may fill this milestone date.
  form.date =
    row.date_precision === "TIME" && row.occurred_at
      ? new Intl.DateTimeFormat("en-CA", {
          timeZone: "Asia/Shanghai",
          year: "numeric",
          month: "2-digit",
          day: "2-digit"
        }).format(new Date(row.occurred_at))
      : row.source_timezone === "Asia/Shanghai"
        ? row.occurred_date || ""
        : "";
  form.first_shipment_confirmed = false;
}
const storeOptions = ref<
  Awaited<ReturnType<typeof getStoreCandidates>>["items"]
>([]);
const reviewMode = ref(false);
const requiresPreview = new Set([
  "START_NURTURE",
  "HANDOVER",
  "FIRST_SHIPMENT",
  "CORRECT_FIRST_SHIPMENT",
  "STOP_CONFIRM",
  "RESTORE",
  "CORRECT_EVENT"
]);
async function searchStores(q = "") {
  try {
    storeOptions.value = (await getStoreCandidates(q)).items;
  } catch (e) {
    error.value = errorText(e);
  }
}
const attachments = ref<string[]>([]);
const uploadBusy = ref(false);
const busy = ref(false);
const error = ref("");
const preview = ref<EventPreview>();
const frozen = ref<EventInput>();
let clientId = "";
const selectedOriginal = computed(() =>
  props.initialEvent?.id === form.event_id
    ? props.initialEvent
    : props.shop.events?.find(x => x.id === form.event_id)
);
const effectiveAction = computed(() =>
  form.action === "CORRECT_EVENT" ? selectedOriginal.value?.type : form.action
);
const stopItems = computed(() =>
  (props.shop.stop_items || []).filter(
    x =>
      props.shop.capabilities?.record ||
      props.shop.capabilities?.manage ||
      (x.kind === "FUNDS" && props.shop.capabilities?.finance)
  )
);
function fillOriginal() {
  if (form.action !== "CORRECT_EVENT" || !selectedOriginal.value) return;
  const data = selectedOriginal.value.payload || {};
  Object.assign(form, {
    seller_sku: String(data.seller_sku || ""),
    parent_status:
      data.is_parent === false
        ? "NO"
        : data.is_parent === true
          ? "YES"
          : "UNKNOWN",
    creation_status:
      data.first_creation === true
        ? "YES"
        : data.first_creation === false
          ? "NO"
          : "UNKNOWN",
    shipment_id: String(data.shipment_id || ""),
    dispatch_batch_id: String(data.dispatch_batch_id || ""),
    quantity:
      data.quantity === null || data.quantity === undefined
        ? ""
        : String(data.quantity),
    ad_object_id: String(data.object_id || ""),
    before: String(data.before || ""),
    after: String(data.after || data.change || "")
  });
}
watch(() => [form.action, form.event_id], fillOriginal);
const shipment = computed(() =>
  [
    "FIRST_SHIPMENT",
    "CORRECT_FIRST_SHIPMENT",
    "SHIPMENT_DISPATCHED",
    "LOGISTICS_SIGNED",
    "AMAZON_RECEIVED",
    "INVENTORY_AVAILABLE"
  ].includes(effectiveAction.value)
);
const listing = computed(() =>
  ["NURTURE_EVIDENCE", "LISTING_CREATED", "LISTING_OBSERVED"].includes(
    effectiveAction.value
  )
);
const title = computed(
  () => actions.find(x => x.value === form.action)?.name || "登记事实"
);
watch(open, async value => {
  if (!value) return;
  Object.assign(form, {
    action: props.initialAction || "NURTURE_EVIDENCE",
    date: "",
    reason: "",
    seller_sku: "",
    parent_status: "UNKNOWN",
    creation_status: "UNKNOWN",
    source_event_ref: "",
    first_shipment_confirmed: false,
    shipment_id: "",
    dispatch_batch_id: "",
    quantity: "",
    owner_user_id: props.shop.owner_user_id
      ? String(props.shop.owner_user_id)
      : "",
    portal_store_id: props.shop.identity?.portal_store_id
      ? String(props.shop.identity.portal_store_id)
      : "",
    name: "",
    item_id: "",
    title: "",
    status: "PENDING",
    due_date: "",
    event_id: props.initialEvent?.id || "",
    account_status: "UNVERIFIED",
    ad_object_id: "",
    before: "",
    after: "",
    source_timezone: props.shop.timezone || "",
    sid: props.shop.sid || "",
    seller_id: props.shop.identity?.seller_id || "",
    marketplace_id: props.shop.identity?.marketplace_id || "",
    currency: props.shop.currency || "",
    new_shop_confirmed: false,
    resume_nurture: false,
    gap_reason: "",
    import_stage: "OPERATING"
  });
  attachments.value = [];
  fillOriginal();
  error.value = "";
  preview.value = undefined;
  reviewMode.value = false;
  frozen.value = undefined;
  clientId = crypto.randomUUID();
  const results = await Promise.allSettled([
    getOwnerCandidates(props.shop.id),
    getStoreCandidates()
  ]);
  if (results[0].status === "fulfilled") owners.value = results[0].value.items;
  if (results[1].status === "fulfilled")
    storeOptions.value = results[1].value.items;
  shipmentSources.value = [];
  if (props.shop.capabilities?.manage) {
    try {
      const result = await getShopEvents(props.shop.id, {
        type: "SHIPMENT_DISPATCHED",
        size: 100
      });
      if (open.value)
        shipmentSources.value = result.items.filter(
          item =>
            item.type === "SHIPMENT_DISPATCHED" &&
            item.evidence_status === "VERIFIED"
        );
      if (
        props.initialEvent?.type === "SHIPMENT_DISPATCHED" &&
        props.initialEvent.evidence_status === "VERIFIED"
      ) {
        if (
          !shipmentSources.value.some(item => item.id === props.initialEvent.id)
        )
          shipmentSources.value.unshift(props.initialEvent);
        form.source_event_ref = props.initialEvent.id;
        selectShipmentSource(form.source_event_ref);
      }
    } catch (e) {
      if (open.value) error.value = errorText(e);
    }
  }
});
function input(): EventInput {
  const payload: Record<string, unknown> = { reason: form.reason.trim() };
  if (listing.value)
    Object.assign(payload, {
      seller_sku: form.seller_sku.trim(),
      is_parent:
        form.parent_status === "UNKNOWN" ? null : form.parent_status === "YES",
      first_creation:
        form.creation_status === "UNKNOWN"
          ? null
          : form.creation_status === "YES",
      source: "manual"
    });
  if (shipment.value)
    Object.assign(payload, {
      shipment_id: form.shipment_id.trim(),
      dispatch_batch_id: form.dispatch_batch_id.trim(),
      quantity: form.quantity === "" ? null : Number(form.quantity),
      unit: "件"
    });
  if (
    ["FIRST_SHIPMENT", "CORRECT_FIRST_SHIPMENT"].includes(form.action) &&
    form.source_event_ref
  )
    payload.source_event_ref = form.source_event_ref;
  if (["START_NURTURE", "HANDOVER", "OWNER_CHANGE"].includes(form.action))
    payload.owner_user_id = form.owner_user_id
      ? Number(form.owner_user_id)
      : undefined;
  if (["START_NURTURE", "HANDOVER"].includes(form.action))
    payload.new_shop_confirmed = form.new_shop_confirmed;
  if (form.action === "BIND_IDENTITY")
    Object.assign(payload, {
      portal_store_id: Number(form.portal_store_id),
      sid: form.sid.trim(),
      seller_id: form.seller_id.trim(),
      marketplace_id: form.marketplace_id.trim(),
      timezone: form.source_timezone || null,
      currency: form.currency || null
    });
  if (form.action === "RESTORE")
    Object.assign(payload, {
      resume_nurture: form.resume_nurture,
      gap_reason: form.gap_reason
    });
  if (form.action === "IMPORT_OLD") payload.stage = form.import_stage;
  if (form.action === "RENAME") payload.name = form.name.trim();
  if (form.action === "ACCOUNT_STATUS") payload.status = form.account_status;
  if (form.action === "STOP_ITEM")
    Object.assign(payload, {
      item_id: form.item_id.trim() || undefined,
      title: form.title.trim(),
      status: form.status,
      owner_user_id: form.owner_user_id
        ? Number(form.owner_user_id)
        : undefined,
      due_date: form.due_date || null
    });
  if (form.action === "VERIFY_EVENT") payload.event_id = form.event_id;
  if (effectiveAction.value === "AD_CHANGED")
    Object.assign(payload, {
      ad_type: "SP",
      object_id: form.ad_object_id.trim(),
      change: `调整前：${form.before}；调整后：${form.after}`,
      before: form.before,
      after: form.after,
      execution_status: "UNVERIFIED"
    });
  return {
    action: form.action,
    version: props.shop.version,
    occurred_date: form.date || null,
    payload:
      form.action === "CORRECT_EVENT"
        ? {
            event_id: form.event_id,
            reason: form.reason.trim(),
            replacement: payload
          }
        : payload,
    evidence: [...attachments.value],
    client_request_id: clientId
  };
}
async function review() {
  error.value = "";
  if (
    ["FIRST_SHIPMENT", "CORRECT_FIRST_SHIPMENT"].includes(form.action) &&
    !form.first_shipment_confirmed
  ) {
    error.value = "请明确核实该笔为本店首次实际发货，不能只依据最早采集记录。";
    return;
  }
  if (
    !form.reason.trim() ||
    (!form.date &&
      !["BIND_IDENTITY", "RENAME", "OWNER_CHANGE", "VERIFY_EVENT"].includes(
        form.action
      ))
  ) {
    error.value = "请填写真实发生日期和登记依据。";
    return;
  }
  if (listing.value && !form.seller_sku.trim()) {
    error.value = "请填写Seller SKU。";
    return;
  }
  if (shipment.value && !form.shipment_id.trim()) {
    error.value = "请填写货件或交运编号。";
    return;
  }
  busy.value = true;
  try {
    frozen.value = input();
    if (requiresPreview.has(form.action))
      preview.value = await previewShopEvent(props.shop.id, frozen.value);
    reviewMode.value = true;
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
async function save() {
  if (!reviewMode.value || !frozen.value || busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    await saveShopEvent(props.shop.id, {
      ...frozen.value,
      preview_token: preview.value?.preview_token
    });
    open.value = false;
    emit("saved");
  } catch (e) {
    error.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <el-drawer
    v-model="open"
    :title="`${shop.name} · ${title}`"
    class="studio-drawer"
    size="min(620px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!busy"
    :show-close="!busy"
  >
    <div class="store-lifecycle sl-stack">
      <NoticeBar
        title="以实际发生事实和凭证为依据"
        description="登记候选不会直接判完成；计划、审批通过、首次观察可售不能替代首次实际发货。"
        tone="info"
      />
      <p v-if="error" class="sl-error" role="alert">{{ error }}</p>
      <template v-if="reviewMode"
        ><dl class="sl-facts">
          <dt>动作</dt>
          <dd>{{ title }}</dd>
          <dt>实际发生日期</dt>
          <dd>{{ form.date || "未提供" }}</dd>
          <dt>依据</dt>
          <dd>{{ form.reason }}</dd>
          <template
            v-for="fact in payloadFacts(frozen?.payload).filter(
              x => x.name !== '登记依据'
            )"
            :key="fact.name"
            ><dt>{{ fact.name }}</dt>
            <dd>{{ fact.value }}</dd></template
          >
          <template v-if="preview"
            ><dt>影响日期</dt>
            <dd>
              {{
                preview.affected_dates?.join("、") || "未涉及已生成的历史日账"
              }}
            </dd></template
          >
          <dt>核对说明</dt>
          <dd>
            <template v-if="frozen?.action === 'FIRST_SHIPMENT'">
              确认后记为首次实际发货；{{ form.date }}
              当天及以后不再计养店任务，之前的记录保留。
            </template>
            <template v-else>
              请核对实际日期、依据和影响范围；尚未核验的候选记录不会自动计为完成。
            </template>
          </dd>
        </dl></template
      >
      <el-form v-else label-position="top" :disabled="busy || uploadBusy">
        <el-form-item label="登记动作"
          ><el-select v-model="form.action"
            ><el-option
              v-for="action in available"
              :key="action.value"
              :value="action.value"
              :label="action.name" /></el-select
        ></el-form-item>
        <el-form-item label="实际发生日期"
          ><el-date-picker
            v-model="form.date"
            type="date"
            value-format="YYYY-MM-DD"
            placeholder="不以录入日期代替发生日期"
        /></el-form-item>
        <template
          v-if="
            ['FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT'].includes(form.action)
          "
        >
          <p class="sl-muted">
            首发日期按北京时间记录，所选日期当天起不再计养店任务。
          </p>
          <el-form-item label="关联已核验发货事实（可选）"
            ><el-select
              v-model="form.source_event_ref"
              clearable
              filterable
              placeholder="选择已核验记录，或凭真实单据手工登记"
              @change="selectShipmentSource"
              ><el-option
                v-for="item in shipmentSources"
                :key="item.id"
                :value="item.id"
                :label="`${item.occurred_date || item.occurred_at || '日期待核'} · ${item.payload?.shipment_id || '货件未标明'}`" /></el-select
          ></el-form-item>
          <el-checkbox v-model="form.first_shipment_confirmed"
            >已核实这是本店首次实际发货，有真实交运凭证</el-checkbox
          >
        </template>
        <p v-if="candidateActions.includes(form.action)" class="sl-muted">
          发生日期按店铺时区
          {{ shop.timezone || "尚未核验" }} 登记；来源日期无法对齐时保留候选。
        </p>
        <el-form-item v-if="listing" label="Seller SKU" required
          ><el-input v-model="form.seller_sku" maxlength="200" /><span
            class="sl-muted"
            >仅非父体首次成功创建；编辑、重试和重复回执不算新建。</span
          ></el-form-item
        >
        <div v-if="listing" class="sl-form-grid">
          <el-form-item label="是否父体"
            ><el-select v-model="form.parent_status"
              ><el-option label="待核" value="UNKNOWN" /><el-option
                label="非父体"
                value="NO" /><el-option label="父体" value="YES" /></el-select
          ></el-form-item>
          <el-form-item label="是否首次成功创建"
            ><el-select v-model="form.creation_status"
              ><el-option label="待核" value="UNKNOWN" /><el-option
                label="首次创建"
                value="YES" /><el-option
                label="编辑或重试"
                value="NO" /></el-select
          ></el-form-item>
        </div>
        <template v-if="shipment"
          ><el-form-item label="货件 / 交运编号" required
            ><el-input v-model="form.shipment_id"
          /></el-form-item>
          <div class="sl-form-grid">
            <el-form-item label="独立发出批次编号"
              ><el-input v-model="form.dispatch_batch_id" /></el-form-item
            ><el-form-item label="有证据的实际件数"
              ><el-input
                v-model="form.quantity"
                inputmode="numeric"
                placeholder="未知留空，不填0"
            /></el-form-item></div
        ></template>
        <el-form-item
          v-if="
            ['START_NURTURE', 'HANDOVER', 'OWNER_CHANGE', 'STOP_ITEM'].includes(
              form.action
            )
          "
          label="负责人"
          ><el-select
            v-model="form.owner_user_id"
            filterable
            placeholder="选择已具备店铺权限的员工"
            ><el-option
              v-for="owner in owners"
              :key="owner.id"
              :label="owner.name"
              :value="String(owner.id)" /></el-select
        ></el-form-item>
        <el-form-item v-if="['START_NURTURE', 'HANDOVER'].includes(form.action)"
          ><el-checkbox v-model="form.new_shop_confirmed"
            >已核实为新店且具备操作条件，从所选日期开始养店</el-checkbox
          ></el-form-item
        >
        <template v-if="form.action === 'BIND_IDENTITY'"
          ><el-form-item label="门户正式店铺" required
            ><el-select
              v-model="form.portal_store_id"
              filterable
              remote
              :remote-method="searchStores"
              placeholder="搜索尚未关联的授权店铺"
              ><el-option
                v-if="shop.identity?.portal_store_id"
                :value="String(shop.identity.portal_store_id)"
                :label="shop.name" /><el-option
                v-for="store in storeOptions"
                :key="store.id"
                :value="String(store.id)"
                :label="store.name" /></el-select
          ></el-form-item>
          <div class="sl-form-grid">
            <el-form-item label="SID" required
              ><el-input v-model="form.sid" /></el-form-item
            ><el-form-item label="卖家账号ID" required
              ><el-input v-model="form.seller_id" /></el-form-item
            ><el-form-item label="marketplace ID" required
              ><el-input v-model="form.marketplace_id" /></el-form-item
            ><el-form-item label="币种"
              ><el-input v-model="form.currency" maxlength="3"
            /></el-form-item>
          </div>
          <el-form-item label="站点IANA时区"
            ><el-input
              v-model="form.source_timezone"
              placeholder="例如 Europe/London；未知留空待核" /></el-form-item
        ></template>
        <el-form-item v-if="form.action === 'IMPORT_OLD'" label="核验的当前阶段"
          ><el-select v-model="form.import_stage"
            ><el-option
              v-for="value in [
                'UNVERIFIED',
                'OPERATING',
                'STOPPING',
                'STOPPED'
              ]"
              :key="value"
              :value="value"
              :label="label(value)" /></el-select
        ></el-form-item>
        <template
          v-if="
            form.action === 'RESTORE' &&
            shop.nurture?.new_shop_confirmed &&
            !shop.nurture.first_shipment_date
          "
          ><el-checkbox v-model="form.resume_nurture"
            >确认继续原养店周期，不创建第二个新店周期</el-checkbox
          ><el-form-item label="停用空档处理依据" required
            ><el-input
              v-model="form.gap_reason"
              type="textarea" /></el-form-item
        ></template>
        <el-form-item v-if="form.action === 'RENAME'" label="新店铺名" required
          ><el-input v-model="form.name"
        /></el-form-item>
        <el-form-item
          v-if="form.action === 'ACCOUNT_STATUS'"
          label="账号核验结论"
          ><el-select v-model="form.account_status"
            ><el-option
              v-for="state in ['UNVERIFIED', 'NORMAL', 'AT_RISK', 'STOPPED']"
              :key="state"
              :label="label(state)"
              :value="state" /></el-select
        ></el-form-item>
        <template v-if="form.action === 'STOP_ITEM'"
          ><el-form-item label="处置事项" required
            ><el-select v-model="form.item_id"
              ><el-option
                v-for="item in stopItems"
                :key="item.id"
                :value="item.id"
                :label="
                  {
                    INVENTORY: '库存处置',
                    FUNDS: '余额处置',
                    APPROVAL: '未完审批',
                    ARCHIVE: '资料归档'
                  }[item.kind] || item.kind
                " /></el-select></el-form-item
          ><el-form-item label="状态"
            ><el-select v-model="form.status"
              ><el-option label="待处理" value="PENDING" /><el-option
                label="处理中"
                value="IN_PROGRESS" /><el-option
                label="已完成（需凭证和核验职责）"
                value="COMPLETED" /></el-select></el-form-item
          ><el-form-item label="截止日"
            ><el-date-picker
              v-model="form.due_date"
              type="date"
              value-format="YYYY-MM-DD" /></el-form-item
        ></template>
        <template v-if="['VERIFY_EVENT', 'CORRECT_EVENT'].includes(form.action)"
          ><el-form-item label="核验候选事实" required
            ><el-select v-model="form.event_id"
              ><el-option
                v-if="initialEvent"
                :value="initialEvent.id"
                :label="`${label(initialEvent.type)} · ${initialEvent.occurred_date || '实际日期待核'}`" /><el-option
                v-for="item in (shop.events || []).filter(
                  x =>
                    !isSourceObservation(x) &&
                    (form.action === 'CORRECT_EVENT' ||
                      x.evidence_status === 'PENDING') &&
                    x.id !== initialEvent?.id
                )"
                :key="item.id"
                :value="item.id"
                :label="`${label(item.type)} · ${item.occurred_date || '实际日期待核'}`" /></el-select
          ></el-form-item>
          <p class="sl-muted">
            确认后追加核验事实并保留原候选；凭证不足时请保留待核。
          </p></template
        >
        <template v-if="effectiveAction === 'AD_CHANGED'"
          ><el-form-item label="SP广告对象ID" required
            ><el-input v-model="form.ad_object_id" /></el-form-item
          ><el-form-item label="调整前"
            ><el-input v-model="form.before" /></el-form-item
          ><el-form-item label="调整后"
            ><el-input v-model="form.after" /></el-form-item
        ></template>
        <el-form-item label="事实依据 / 补录或更正原因" required
          ><el-input
            v-model="form.reason"
            type="textarea"
            :rows="3"
            maxlength="1000"
            show-word-limit
        /></el-form-item>
        <RecordAttachments
          v-model="attachments"
          object-type="profile"
          :object-id="shop.id"
          :version="shop.version"
          :disabled="busy"
          @busy="uploadBusy = $event"
        />
      </el-form>
    </div>
    <template #footer
      ><el-button
        class="studio-ghost"
        :disabled="busy"
        @click="reviewMode ? (reviewMode = false) : (open = false)"
        >{{ reviewMode ? "返回修改" : "取消" }}</el-button
      ><el-button
        class="studio-primary"
        :disabled="uploadBusy"
        :loading="busy"
        @click="reviewMode ? save() : review()"
        >{{
          reviewMode
            ? "确认保存事实"
            : requiresPreview.has(form.action)
              ? "预览影响并核对"
              : "核对记录"
        }}</el-button
      ></template
    >
  </el-drawer>
</template>
