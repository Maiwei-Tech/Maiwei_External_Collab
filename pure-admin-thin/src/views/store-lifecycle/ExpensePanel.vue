<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { isAxiosError } from "axios";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  createExpense,
  editExpense,
  deleteExpense,
  getExpense,
  getShop,
  getExpenseCategories,
  listExpenses,
  previewExpense,
  submitExpense,
  recoverExpense,
  resubmitExpense,
  uploadExpenseAttachment,
  removeExpenseAttachment,
  downloadAttachment,
  type Expense,
  type ExpenseCategory,
  type ExpenseInput,
  type ExpensePreview,
  type ExpenseList,
  type Shop
} from "@/api/store-lifecycle";
import type { ApprovalDetailTarget } from "@/api/store-lifecycle";
import ApprovalDetailDrawer from "./ApprovalDetailDrawer.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import StorePicker from "./StorePicker.vue";
import StoreApprovalsHub from "./StoreApprovalsHub.vue";
import PaymentHistory from "./PaymentHistory.vue";
import DetailsPanel from "./DetailsPanel.vue";
import PortalApprovalDrawer from "./PortalApprovalDrawer.vue";
import { errorText, label, dateText, tone, numberText } from "./shared";
const props = defineProps<{
  shopId?: string;
  shop?: Shop;
  embedded?: boolean;
  startNew?: boolean;
  preferredCategory?: string;
}>();
const emit = defineEmits<{ closeNew: [] }>();
const route = useRoute();
const router = useRouter();
const filterShop = ref(props.shopId || "");
const savedType =
  props.embedded && route.query.detail_shop === props.shopId
    ? String(route.query.detail_expense || "")
    : "";
const expenseType = ref(
  props.preferredCategory === "CREDIT_CARD_TOPUP"
    ? "EXPENSE"
    : [
          "PAYMENT",
          "EXPENSE",
          ...(props.shop?.capabilities.finance
            ? ["operating_expenses", "balance"]
            : [])
        ].includes(savedType)
      ? savedType
      : "PAYMENT"
);
const expenseChoices = computed(() => [
  { value: "PAYMENT", label: "付款申请" },
  { value: "EXPENSE", label: "信用卡充值" },
  ...(props.shop?.capabilities.finance
    ? [
        { value: "operating_expenses", label: "实际经营费用" },
        { value: "balance", label: "账户余额" }
      ]
    : [])
]);
const paymentOpen = ref(false);
const paymentRefresh = ref(0);
const topupRefresh = ref(0);
const detailTarget = ref<ApprovalDetailTarget>();
const scope = ref("mine");
const status = ref("");
const appliedFilters = ref({ scope: scope.value, status: status.value });
const page = ref(1);
const result = ref<ExpenseList>();
const loading = ref(false);
const error = ref("");
let listSequence = 0;
const open = ref(false);
const busy = ref(false);
const formError = ref("");
const row = ref<Expense>();
const preview = ref<ExpensePreview>();
const attachmentLimit = 5;
const attachmentMaxBytes = 10 * 1024 * 1024;
const attachmentExtensions = [".pdf", ".jpg", ".jpeg", ".png", ".xlsx"];
const attachmentInput = ref<HTMLInputElement>();
const queuedAttachments = ref<File[]>([]);
const attachmentError = ref("");
const pendingUpload = ref<{ file: File; expense: Expense }>();
const attachmentCount = computed(
  () => (row.value?.attachments?.length || 0) + queuedAttachments.value.length
);
const categories = ref<ExpenseCategory[]>([]);
const categoryReason = ref("");
const categoryLoading = ref(false);
let categorySequence = 0;
let categoryRequest: { shop: string; promise: Promise<void> } | undefined;
const stage = ref<"edit" | "review" | "result">("edit");
const uncertain = ref(false);
const pendingDraft = ref<ExpenseInput>();
const form = reactive<ExpenseInput>({
  shop: "",
  category: "",
  amount: "",
  currency: "",
  reason: "",
  extended_fields: {}
});
const category = computed(() =>
  categories.value.find(x => x.id === form.category)
);
const currentExtendedFields = computed(() => {
  const values: ExpenseInput["extended_fields"] = {};
  for (const field of category.value?.fields || []) {
    const value = form.extended_fields[field.key];
    if (
      value !== undefined &&
      (!field.options?.length ||
        field.options.some(option => option.value === value))
    )
      values[field.key] = value;
  }
  return values;
});
const editable = computed(
  () =>
    !busy.value &&
    !uncertain.value &&
    (!row.value || row.value.capabilities.can_edit) &&
    [undefined, "DRAFT", "READY"].includes(row.value?.submit_status)
);
const canPreview = computed(
  () =>
    editable.value &&
    category.value?.enabled &&
    row.value?.capabilities.can_submit !== false
);
const needsRecovery = computed(
  () =>
    uncertain.value ||
    ["UNKNOWN", "SUBMITTING"].includes(row.value?.submit_status)
);
function approvalText(expense: Expense) {
  if (
    ["UNKNOWN", "SUBMITTING"].includes(expense.submit_status) ||
    readLock(expense.id)
  )
    return "审批状态待核";
  if (
    !expense.instance_code &&
    ["DRAFT", "READY"].includes(expense.submit_status)
  )
    return label("NOT_SUBMITTED");
  return expense.approval_status === "PENDING"
    ? "审批中"
    : label(expense.approval_status);
}
const canConfirm = computed(
  () =>
    preview.value &&
    row.value?.capabilities.can_submit &&
    !needsRecovery.value &&
    Date.parse(preview.value.expires_at) > Date.now()
);
function lock(id: string, value: boolean) {
  uncertain.value = value;
  try {
    if (value) sessionStorage.setItem(`store-lifecycle-uncertain:${id}`, "1");
    else sessionStorage.removeItem(`store-lifecycle-uncertain:${id}`);
  } catch {
    /* The server remains authoritative if storage is unavailable. */
  }
}
function readLock(id: string) {
  try {
    return sessionStorage.getItem(`store-lifecycle-uncertain:${id}`) === "1";
  } catch {
    return false;
  }
}
function adopt(expense: Expense) {
  if (
    row.value?.approval_status !== expense.approval_status ||
    row.value?.instance_code !== expense.instance_code
  )
    topupRefresh.value++;
  row.value = expense;
  Object.assign(form, {
    shop: expense.shop_id,
    category: expense.category,
    amount: expense.amount,
    currency: expense.currency,
    reason: expense.reason,
    extended_fields: { ...expense.extended_fields }
  });
  uncertain.value = readLock(expense.id);
}
async function load() {
  if (expenseType.value !== "EXPENSE") return;
  const seq = ++listSequence;
  loading.value = true;
  error.value = "";
  try {
    const rows = await listExpenses({
      shop: filterShop.value || undefined,
      scope: appliedFilters.value.scope,
      status: appliedFilters.value.status || undefined,
      page: page.value,
      size: 20
    });
    if (seq === listSequence) result.value = rows;
  } catch (e) {
    if (seq === listSequence) {
      result.value = undefined;
      error.value = errorText(e);
    }
  } finally {
    if (seq === listSequence) loading.value = false;
  }
}
function applyFilters() {
  appliedFilters.value = { scope: scope.value, status: status.value };
  page.value = 1;
  load();
}
function loadCategories() {
  const shop = form.shop;
  if (categoryRequest?.shop === shop) return categoryRequest.promise;
  const promise = fetchCategories(shop).finally(() => {
    if (categoryRequest?.promise === promise) categoryRequest = undefined;
  });
  categoryRequest = { shop, promise };
  return promise;
}
async function fetchCategories(shop: string) {
  const seq = ++categorySequence;
  categories.value = [];
  categoryReason.value = "";
  categoryLoading.value = !!shop;
  if (!shop) return;
  try {
    const [data, selectedShop] = await Promise.all([
      getExpenseCategories(shop),
      getShop(shop)
    ]);
    if (seq !== categorySequence) return;
    categories.value = data.items;
    categoryReason.value = data.capabilities.reason || "";
    if (!row.value && !data.items.some(x => x.id === form.category)) {
      form.category = props.preferredCategory
        ? data.items.find(
            x => x.id === props.preferredCategory && x.draft_allowed
          )?.id || ""
        : data.items.find(x => x.draft_allowed)?.id || "";
      form.currency =
        (data.items
          .find(x => x.id === form.category)
          ?.currencies.includes(selectedShop.currency)
          ? selectedShop.currency
          : data.items.find(x => x.id === form.category)?.currencies[0]) || "";
    }
  } catch (e) {
    if (seq === categorySequence) categoryReason.value = errorText(e);
  } finally {
    if (seq === categorySequence) categoryLoading.value = false;
  }
}
function start() {
  if (expenseType.value !== "EXPENSE") {
    expenseType.value = "PAYMENT";
    paymentOpen.value = true;
    return;
  }
  row.value = undefined;
  preview.value = undefined;
  uncertain.value = false;
  formError.value = "";
  resetAttachments();
  pendingDraft.value = undefined;
  Object.assign(form, {
    shop: filterShop.value || props.shopId || "",
    category: "",
    amount: "",
    currency: "",
    reason: "",
    extended_fields: {},
    client_request_id: crypto.randomUUID()
  });
  stage.value = "edit";
  open.value = true;
  loadCategories();
}
async function inspect(expense: Pick<Expense, "id">) {
  formError.value = "";
  preview.value = undefined;
  resetAttachments();
  pendingDraft.value = undefined;
  open.value = true;
  busy.value = true;
  try {
    const data = await getExpense(expense.id);
    adopt(data);
    stage.value =
      data.capabilities.can_edit && !uncertain.value ? "edit" : "result";
    await loadCategories();
  } catch (e) {
    row.value = undefined;
    stage.value = "result";
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
function validate() {
  if (!form.shop || !category.value?.draft_allowed)
    return "请选择店铺和支持保存草稿的费用类别。";
  if (
    !/^(?:0|[1-9]\d{0,13})(?:\.\d{1,4})?$/.test(form.amount) ||
    !/[1-9]/.test(form.amount)
  )
    return "金额需大于0，整数最多14位；小数精度按币种校验。";
  if (!category.value.currencies.includes(form.currency))
    return "请选择此类别支持的币种。";
  if (!form.reason.trim() || form.reason.trim().length > 500)
    return "申请事由需为1至500字。";
  for (const field of category.value.fields)
    if (
      field.required &&
      !String(currentExtendedFields.value[field.key] ?? "").trim()
    )
      return `请填写${field.label}。`;
  return "";
}
async function persist() {
  const message = validate();
  if (message) throw new Error(message);
  const data: ExpenseInput = {
    shop: form.shop,
    category: form.category,
    amount: form.amount,
    currency: form.currency,
    reason: form.reason.trim(),
    extended_fields: { ...currentExtendedFields.value },
    ...(row.value
      ? { version: row.value.version }
      : { client_request_id: form.client_request_id })
  };
  if (!row.value) {
    const attempt = pendingDraft.value ?? data;
    try {
      adopt(await createExpense(attempt));
    } catch (e) {
      // A rejected input can be corrected. An uncertain save must retry the same payload.
      if (!isAxiosError(e) || e.response?.status !== 422)
        pendingDraft.value = attempt;
      throw e;
    }
    pendingDraft.value = undefined;
  } else adopt(await editExpense(row.value.id, data));
  preview.value = undefined;
}
async function save(review = false) {
  if (busy.value || !editable.value) return;
  formError.value = validate();
  if (formError.value) return;
  attachmentError.value = "";
  if (
    review &&
    category.value?.required_attachments &&
    !attachmentCount.value
  ) {
    attachmentError.value = "请添加凭证后再核对申请。";
    return;
  }
  busy.value = true;
  try {
    if (pendingUpload.value && !(await reconcileAttachment())) return;
    await persist();
    if (await saveAttachments()) {
      if (review) {
        preview.value = await previewExpense(row.value.id, row.value.version);
        adopt(preview.value.expense);
        stage.value = "review";
      } else ElMessage.success("草稿已保存，尚未发起飞书审批。");
    }
    await load();
  } catch (e) {
    formError.value =
      e instanceof Error && !("response" in e) && validate()
        ? validate()
        : errorText(e);
  } finally {
    busy.value = false;
  }
}
async function confirm() {
  if (busy.value || !canConfirm.value) return;
  busy.value = true;
  formError.value = "";
  const id = row.value.id;
  lock(id, true);
  try {
    const data = await submitExpense(
      id,
      row.value.version,
      preview.value.preview_token
    );
    adopt(data);
    lock(id, ["UNKNOWN", "SUBMITTING"].includes(data.submit_status));
    stage.value = "result";
    preview.value = undefined;
    await load();
  } catch (e) {
    const message = errorText(e);
    const status = isAxiosError(e) ? e.response?.status : undefined;
    formError.value = `${message} 本次结果尚未确认，请核实原提交。`;
    stage.value = "result";
    try {
      const current = await getExpense(id);
      adopt(current);
      if (
        (status === 409 || status === 422) &&
        current.capabilities.can_edit &&
        ["DRAFT", "READY"].includes(current.submit_status)
      ) {
        lock(id, false);
        preview.value = undefined;
        stage.value = "edit";
        formError.value = message;
        await loadCategories();
      }
    } catch {
      /* Keep the original request and its recovery lock. */
    }
  } finally {
    busy.value = false;
  }
}
async function recover() {
  if (!row.value || busy.value) return;
  busy.value = true;
  formError.value = "";
  try {
    const data = await recoverExpense(row.value.id);
    adopt(data);
    lock(data.id, ["UNKNOWN", "SUBMITTING"].includes(data.submit_status));
    preview.value = undefined;
    stage.value =
      data.capabilities.can_edit && !uncertain.value ? "edit" : "result";
    await load();
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
function resetAttachments() {
  queuedAttachments.value = [];
  pendingUpload.value = undefined;
  attachmentError.value = "";
}
function selectAttachments(event: Event) {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files || []);
  input.value = "";
  if (!editable.value || pendingDraft.value || !files.length) return;
  attachmentError.value = "";
  if (files.length + attachmentCount.value > attachmentLimit) {
    attachmentError.value = `最多添加 ${attachmentLimit} 份凭证，请减少本次选择的文件。`;
    return;
  }
  const invalidFile = files.find(
    file =>
      !attachmentExtensions.includes(
        file.name.match(/\.[^.]+$/)?.[0].toLowerCase() || ""
      ) ||
      !file.size ||
      file.size > attachmentMaxBytes
  );
  if (invalidFile) {
    attachmentError.value = `「${invalidFile.name}」无法添加。请选择不超过 10 MB 的 PDF、JPG、PNG 或 XLSX 文件。`;
    return;
  }
  queuedAttachments.value.push(...files);
}
function removeQueuedAttachment(index: number) {
  if (
    !editable.value ||
    pendingDraft.value ||
    pendingUpload.value?.file === queuedAttachments.value[index]
  )
    return;
  queuedAttachments.value.splice(index, 1);
  attachmentError.value = "";
}
async function reconcileAttachment() {
  const { expense, file } = pendingUpload.value;
  try {
    const latest = await getExpense(expense.id);
    if (latest.version === expense.version) return true;
    const added = latest.attachments.filter(
      attachment =>
        !expense.attachments.some(original => original.id === attachment.id)
    );
    if (latest.version === expense.version + 1 && added.length === 1) {
      const [attachment] = added;
      if (
        attachment.name === file.name &&
        attachment.size === file.size &&
        "sha256" in attachment
      ) {
        const digest = await crypto.subtle.digest(
          "SHA-256",
          await file.arrayBuffer()
        );
        const checksum = Array.from(new Uint8Array(digest), byte =>
          byte.toString(16).padStart(2, "0")
        ).join("");
        if (attachment.sha256 === checksum) {
          row.value = latest;
          queuedAttachments.value.shift();
          pendingUpload.value = undefined;
          return true;
        }
      }
    }
    attachmentError.value =
      "草稿已在别处更新，请重新打开草稿，查看已保存的凭证。";
  } catch {
    attachmentError.value = `暂时无法核对「${file.name}」的上传结果，请重试。`;
  }
  return false;
}
async function saveAttachments() {
  while (queuedAttachments.value.length) {
    const [file] = queuedAttachments.value;
    const expense = row.value;
    try {
      adopt(await uploadExpenseAttachment(expense.id, expense.version, file));
      queuedAttachments.value.shift();
      pendingUpload.value = undefined;
    } catch (e) {
      const status = isAxiosError(e) ? e.response?.status : undefined;
      pendingUpload.value =
        !status || status >= 500 ? { file, expense } : undefined;
      attachmentError.value = pendingUpload.value
        ? `「${file.name}」的上传结果未返回，请再次点击「核对申请」或「保存草稿」。`
        : `「${file.name}」上传未完成。${errorText(e)}`;
      return false;
    }
  }
  return true;
}
async function removeAttachment(id: string) {
  if (!editable.value || pendingUpload.value) return;
  busy.value = true;
  try {
    adopt(await removeExpenseAttachment(row.value.id, id, row.value.version));
    preview.value = undefined;
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
async function download(id: string, name: string) {
  try {
    const blob = await downloadAttachment(id);
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = name;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (e) {
    formError.value = errorText(e);
  }
}
async function removeDraft() {
  if (!row.value || !editable.value) return;
  try {
    await ElMessageBox.confirm(
      "仅删除这份尚未尝试提交的草稿，审计记录仍保留。",
      "删除草稿",
      { confirmButtonText: "删除草稿", cancelButtonText: "保留" }
    );
  } catch {
    return;
  }
  busy.value = true;
  try {
    await deleteExpense(row.value.id, row.value.version);
    open.value = false;
    await load();
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
async function copyDraft() {
  let reason: string;
  try {
    const answer = await ElMessageBox.prompt(
      "填写本次修改重提的原因",
      "复制修改重提",
      {
        inputValidator: value => !!value?.trim() || "请填写原因",
        confirmButtonText: "创建关联草稿",
        cancelButtonText: "取消"
      }
    );
    reason = answer.value;
  } catch {
    return;
  }
  busy.value = true;
  try {
    adopt(await resubmitExpense(row.value.id, reason));
    resetAttachments();
    stage.value = "edit";
    preview.value = undefined;
    await loadCategories();
    await load();
  } catch (e) {
    formError.value = errorText(e);
  } finally {
    busy.value = false;
  }
}
watch(expenseType, value => {
  if (value === "EXPENSE") load();
  if (props.embedded)
    void router.replace({ query: { ...route.query, detail_expense: value } });
});
watch(
  () => props.shop?.capabilities.finance,
  allowed => {
    if (
      !allowed &&
      ["operating_expenses", "balance"].includes(expenseType.value)
    ) {
      expenseType.value = "PAYMENT";
    }
  },
  { immediate: true }
);
watch(
  () => props.shopId,
  id => {
    filterShop.value = id || "";
  }
);
watch(
  filterShop,
  () => {
    page.value = 1;
    load();
  },
  { immediate: true }
);
watch(
  () => form.shop,
  () => {
    if (open.value) {
      preview.value = undefined;
      loadCategories();
    }
  }
);
watch(
  () => form.category,
  () => {
    if (
      !row.value &&
      category.value &&
      !category.value.currencies.includes(form.currency)
    )
      form.currency = category.value.currencies[0] || "";
  }
);
watch(
  () => props.startNew,
  startNew => {
    if (startNew) {
      expenseType.value =
        props.preferredCategory === "CREDIT_CARD_TOPUP" ? "EXPENSE" : "PAYMENT";
      start();
    }
  },
  { immediate: true }
);
defineExpose({ start });
</script>
<template>
  <div class="sl-stack">
    <SegmentedControl
      v-model="expenseType"
      :options="expenseChoices"
      aria-label="选择费用与资金记录"
    />
    <PaymentHistory
      v-if="expenseType === 'PAYMENT'"
      :shop-id="shopId"
      :shop="shop"
      :refresh-key="paymentRefresh"
    >
      <template #actions>
        <StoreApprovalsHub
          v-if="!embedded"
          fixed-flow="PAYMENT"
          :shop-id="shopId"
          hide-history
          @submitted="paymentRefresh++"
        />
        <el-button v-else class="studio-primary" @click="start"
          >新建付款申请</el-button
        >
      </template>
    </PaymentHistory>
    <PaymentHistory
      v-if="expenseType === 'EXPENSE'"
      kind="topup"
      :shop-id="shopId"
      :filter-shop="filterShop"
      :shop="shop"
      :refresh-key="topupRefresh"
      @open-expense="id => inspect({ id })"
      @shop-change="filterShop = $event"
    >
      <template #actions>
        <slot name="actions" />
        <el-button class="studio-primary" @click="start"
          >新建充值申请</el-button
        >
      </template>
    </PaymentHistory>
    <DetailsPanel
      v-if="
        shop?.capabilities.finance &&
        (expenseType === 'operating_expenses' || expenseType === 'balance')
      "
      :shop-id="shop.id"
      finance
      :monitored="shop.monitored"
      :initial-domain="expenseType"
      mode="finance"
    />
    <details v-if="expenseType === 'EXPENSE'" class="sl-list-row" open>
      <summary>门户申请办理（草稿、提交核实等）</summary>
      <SectionCard
        title="门户充值申请办理"
        subtitle="继续填写草稿、核实结果未知的原提交。已发起申请也可在上方历史中查看。"
        flush
      >
        <div class="sl-toolbar">
          <StorePicker v-if="!embedded" v-model="filterShop" /><SegmentedControl
            v-if="result?.capabilities?.can_view_authorized"
            v-model="scope"
            :options="[
              { label: '我的申请', value: 'mine' },
              { label: '授权范围', value: 'authorized' }
            ]"
            aria-label="费用查看范围"
          /><span v-else>我的申请</span
          ><el-select
            v-model="status"
            clearable
            placeholder="发起状态"
            aria-label="发起状态"
            ><el-option
              v-for="value in [
                'DRAFT',
                'READY',
                'SUBMITTING',
                'SUBMITTED',
                'UNKNOWN',
                'CREATE_REJECTED'
              ]"
              :key="value"
              :value="value"
              :label="label(value)" /></el-select
          ><el-button
            class="studio-ghost"
            :loading="loading"
            @click="applyFilters"
            >查询</el-button
          >
        </div>
        <NoticeBar
          v-if="error"
          tone="danger"
          title="费用记录暂不可用"
          :description="error"
          ><template #actions
            ><el-button class="studio-ghost" :loading="loading" @click="load"
              >重试</el-button
            ></template
          ></NoticeBar
        >
        <div v-if="result?.totals?.length" class="sl-table-region sl-pad">
          <table class="sl-data-table">
            <caption>
              按币种汇总符合筛选条件的全部记录。填报金额合计包含筛选到的草稿，到账金额和实际支出以财务记录为准。
            </caption>
            <thead>
              <tr>
                <th>币种 / 记录数</th>
                <th>填报金额合计</th>
                <th>审批通过</th>
                <th>审批中</th>
                <th>结果待核</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="total in result.totals" :key="total.currency">
                <td>{{ total.currency }} · {{ total.request_count }} 笔</td>
                <td>{{ numberText(total.requested_amount, 2) }}</td>
                <td>{{ numberText(total.approved_amount, 2) }}</td>
                <td>{{ numberText(total.pending_amount, 2) }}</td>
                <td>{{ numberText(total.unconfirmed_amount, 2) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div
          v-if="!error"
          v-loading="loading"
          :inert="loading"
          class="sl-table-region"
        >
          <el-table
            :data="result?.items || []"
            class="studio-table"
            row-key="id"
            ><el-table-column
              prop="shop_name"
              label="店铺"
              min-width="130" /><el-table-column
              prop="category_label"
              label="类别"
              min-width="150" /><el-table-column
              label="申请金额（原币）"
              min-width="165"
              align="right"
              ><template #default="{ row: item }"
                >{{ item.currency }} {{ item.amount }}</template
              ></el-table-column
            ><el-table-column label="发起 / 审批状态" min-width="180"
              ><template #default="{ row: item }"
                ><StatusBadge :tone="tone(item.submit_status)">{{
                  label(item.submit_status)
                }}</StatusBadge>
                <div class="sl-muted">
                  {{ approvalText(item) }}
                </div></template
              ></el-table-column
            ><el-table-column
              prop="applicant_name"
              label="申请人"
              min-width="110" /><el-table-column
              label="创建时间"
              min-width="175"
              ><template #default="{ row: item }">{{
                dateText(item.created_at)
              }}</template></el-table-column
            ><el-table-column label="操作" width="120" fixed="right"
              ><template #default="{ row: item }"
                ><button class="sl-row-action" @click="inspect(item)">
                  {{
                    ["UNKNOWN", "SUBMITTING"].includes(item.submit_status) ||
                    readLock(item.id)
                      ? "核实原提交"
                      : item.capabilities.can_edit
                        ? "继续填写"
                        : "查看记录"
                  }}
                </button></template
              ></el-table-column
            ><template #empty
              ><EmptyState
                size="compact"
                :title="
                  loading ? '正在加载费用申请…' : '暂无数据'
                " /></template
          ></el-table>
        </div>
        <template v-if="result && result.total > 20" #footer
          ><el-pagination
            v-model:current-page="page"
            :page-size="20"
            :total="result.total"
            layout="prev, pager, next, total"
            :disabled="loading"
            @current-change="load"
        /></template>
      </SectionCard>
    </details>
    <PortalApprovalDrawer
      v-if="paymentOpen"
      flow="PAYMENT"
      name="付款申请-运营专用"
      :shop-id="shopId"
      @close="
        paymentOpen = false;
        emit('closeNew');
      "
      @submitted="paymentRefresh++"
    />
    <el-drawer
      v-model="open"
      :title="row ? `${row.shop_name} · 信用卡充值申请` : '新建信用卡充值申请'"
      class="studio-drawer"
      size="min(640px, calc(100vw - 24px))"
      append-to-body
      :close-on-click-modal="!busy"
      :close-on-press-escape="!busy"
      :show-close="!busy"
      @close="
        resetAttachments();
        startNew && emit('closeNew');
      "
    >
      <div class="store-lifecycle sl-stack">
        <div v-if="stage === 'edit'" class="sl-muted">
          填写申请并添加凭证，核对后确认提交飞书。
        </div>
        <NoticeBar
          v-if="form.category === 'CREDIT_CARD_TOPUP'"
          tone="info"
          title="申请增加美元月度信用卡额度"
          description="填写本次新增月度额度，每月额度重置。实际生效以财务处理为准；门户留存申请和审批状态，不计算当前可用额度，也不记为实际广告费用。"
        />
        <NoticeBar
          v-if="categoryReason || category?.reason"
          :title="
            category?.enabled ? '提交条件待核验' : '当前流程尚未开通正式提交'
          "
          :description="category?.reason || categoryReason"
        />
        <NoticeBar
          v-if="needsRecovery"
          title="提交结果待核"
          description="保留原申请和请求编号。请核实原提交，不要另建申请重复发送。"
        />
        <p v-if="formError" class="sl-error" role="alert">{{ formError }}</p>
        <NoticeBar
          v-if="pendingDraft"
          title="草稿保存结果未确认"
          description="本次重试仍使用原请求编号和填写内容；请先完成原保存核实，再修改。"
        /><el-form
          v-if="stage === 'edit'"
          label-position="top"
          :disabled="!editable || !!pendingDraft"
        >
          <el-form-item label="店铺" required
            ><StorePicker v-model="form.shop" :disabled="!!row || !editable"
          /></el-form-item>
          <el-form-item label="费用类别" required
            ><el-select
              v-model="form.category"
              :loading="categoryLoading"
              :disabled="!form.shop || categoryLoading"
              :placeholder="form.shop ? '选择费用类别' : '请先选择店铺'"
              ><el-option
                v-for="item in categories"
                :key="item.id"
                :value="item.id"
                :label="item.label + (item.enabled ? '' : '（仅草稿）')"
                :disabled="!item.draft_allowed" /></el-select
          ></el-form-item>
          <div class="sl-form-grid">
            <el-form-item
              :label="
                form.category === 'CREDIT_CARD_TOPUP'
                  ? '本次新增月度额度'
                  : '申请金额'
              "
              required
              ><el-input
                v-model="form.amount"
                inputmode="decimal"
                maxlength="19"
                placeholder="填写大于 0 的金额" /></el-form-item
            ><el-form-item label="币种" required
              ><el-select
                v-model="form.currency"
                :disabled="!category"
                :placeholder="category ? '选择币种' : '请先选择费用类别'"
                ><el-option
                  v-for="c in category?.currencies || []"
                  :key="c"
                  :label="c"
                  :value="c" /></el-select
            ></el-form-item>
          </div>
          <el-form-item label="申请事由" required
            ><el-input
              v-model="form.reason"
              type="textarea"
              :rows="3"
              maxlength="500"
              show-word-limit
          /></el-form-item>
          <el-form-item
            v-for="field in category?.fields || []"
            :key="field.key"
            :label="field.label"
            :required="field.required"
            ><el-date-picker
              v-if="field.type === 'date'"
              :model-value="String(form.extended_fields[field.key] ?? '')"
              type="date"
              value-format="YYYY-MM-DD"
              format="YYYY-MM-DD"
              :placeholder="`选择${field.label}`"
              @update:model-value="
                form.extended_fields[field.key] = $event || ''
              " /><el-select
              v-else-if="field.options?.length"
              :model-value="String(currentExtendedFields[field.key] ?? '')"
              :placeholder="`选择${field.label}`"
              @update:model-value="form.extended_fields[field.key] = $event"
              ><el-option
                v-for="option in field.options"
                :key="option.value"
                v-bind="option" /></el-select
            ><el-input
              v-else
              :model-value="String(form.extended_fields[field.key] ?? '')"
              :type="field.type === 'textarea' ? 'textarea' : 'text'"
              :inputmode="field.type === 'number' ? 'decimal' : 'text'"
              :maxlength="field.max_length || 200"
              @update:model-value="form.extended_fields[field.key] = $event"
          /></el-form-item>
          <el-form-item
            label="凭证附件"
            :required="!!category?.required_attachments"
          >
            <div class="w-full">
              <input
                ref="attachmentInput"
                type="file"
                :accept="attachmentExtensions.join(',')"
                :disabled="!editable || !!pendingDraft"
                multiple
                hidden
                @change="selectAttachments"
              />
              <div class="sl-actions">
                <el-button
                  class="studio-ghost"
                  :disabled="
                    !editable ||
                    !!pendingDraft ||
                    attachmentCount >= attachmentLimit
                  "
                  @click="attachmentInput?.click()"
                  >添加凭证</el-button
                >
                <span class="sl-muted"
                  >已添加 {{ attachmentCount }} /
                  {{ attachmentLimit }} 份，每份最多 10 MB</span
                >
              </div>
              <div v-if="queuedAttachments.length" class="sl-list">
                <div
                  v-for="(file, index) in queuedAttachments"
                  :key="index"
                  class="sl-list-row sl-actions"
                >
                  <span class="sl-muted">{{ file.name }}</span>
                  <el-button
                    class="studio-ghost"
                    :aria-label="`移除 ${file.name}`"
                    :disabled="
                      !editable ||
                      !!pendingDraft ||
                      pendingUpload?.file === file
                    "
                    @click="removeQueuedAttachment(index)"
                    >移除</el-button
                  >
                </div>
              </div>
              <p v-if="attachmentError" class="sl-error" role="alert">
                {{ attachmentError }}
              </p>
            </div>
          </el-form-item>
          <p class="sl-muted">
            申请人：{{
              row?.applicant_name || "当前登录账号"
            }}。不填写完整卡号、CVV或账号密码。
          </p>
        </el-form>
        <template v-else-if="row">
          <NoticeBar
            v-if="row.submit_status === 'SUBMITTED'"
            tone="info"
            title="费用申请已发起"
            description="已发起不等于审批通过、付款或实际消费。"
          />
          <dl class="sl-facts">
            <dt>店铺 / 类别</dt>
            <dd>{{ row.shop_name }} / {{ row.category_label }}</dd>
            <dt>申请金额</dt>
            <dd>{{ row.currency }} {{ row.amount }}</dd>
            <dt>申请事由</dt>
            <dd>{{ row.reason }}</dd>
            <template
              v-for="field in (category?.fields || []).filter(
                f => !['approval_approver', 'approval_department'].includes(f.key)
              )"
              :key="field.key"
            >
              <dt>{{ field.label }}</dt>
              <dd>
                {{
                  field.options?.find(
                    o => o.value === row.extended_fields[field.key]
                  )?.label ||
                  row.extended_fields[field.key] ||
                  "未登记"
                }}
              </dd>
            </template>
            <dt>申请人</dt>
            <dd>{{ preview?.applicant_name || row.applicant_name }}</dd>
            <template v-if="preview?.approver_name || row.approver_name"
              ><dt>本次选定审批人</dt>
              <dd>
                {{ preview?.approver_name || row.approver_name }}
              </dd></template
            >
            <template v-if="preview"
              ><dt>部门</dt>
              <dd>{{ preview.department_name }}</dd>
              <dt>目标流程</dt>
              <dd>{{ preview.flow_name }}</dd>
              <dt>核对有效期</dt>
              <dd>{{ dateText(preview.expires_at) }}</dd></template
            >
            <dt>发起 / 审批</dt>
            <dd>{{ label(row.submit_status) }} / {{ approvalText(row) }}</dd>
            <dt>门户申请编号</dt>
            <dd>{{ row.id }}</dd>
            <dt>审批实例</dt>
            <dd>{{ row.instance_code || "尚未取得" }}</dd>
          </dl>
          <p v-if="row.last_error" class="sl-error">{{ row.last_error }}</p>
          <el-button
            v-if="row.instance_code"
            class="studio-ghost"
            @click="
              detailTarget = {
                flow: 'EXPENSE',
                code: row.instance_code,
                shopId: row.shop_id
              }
            "
            >查看审批详情</el-button
          >
        </template>
        <div v-if="row?.attachments.length" class="sl-list">
          <div
            v-for="file in row.attachments"
            :key="file.id"
            class="sl-list-row sl-actions"
          >
            <button class="sl-row-action" @click="download(file.id, file.name)">
              {{ file.name }}</button
            ><span class="sl-muted">{{ (file.size / 1024).toFixed(1) }} KB</span
            ><el-button
              v-if="stage === 'edit' && editable"
              class="studio-ghost"
              :disabled="!!pendingUpload"
              @click="removeAttachment(file.id)"
              >移除</el-button
            >
          </div>
        </div>
      </div>
      <template #footer
        ><div class="sl-actions">
          <el-button class="studio-ghost" :disabled="busy" @click="open = false"
            >关闭</el-button
          ><template v-if="needsRecovery"
            ><el-button class="studio-primary" :loading="busy" @click="recover"
              >核实原提交</el-button
            ></template
          ><template v-else-if="stage === 'edit'"
            ><el-button
              v-if="row?.capabilities.can_edit"
              class="studio-danger"
              :disabled="busy"
              @click="removeDraft"
              >删除草稿</el-button
            ><el-button
              class="studio-ghost"
              :loading="busy"
              @click="save(false)"
              >保存草稿</el-button
            ><el-button
              class="studio-primary"
              :disabled="!canPreview"
              :loading="busy"
              @click="save(true)"
              >核对申请</el-button
            ></template
          ><template v-else-if="stage === 'review'"
            ><el-button
              class="studio-ghost"
              :disabled="busy"
              @click="
                stage = 'edit';
                preview = undefined;
              "
              >返回修改</el-button
            ><el-button
              class="studio-primary"
              :disabled="!canConfirm"
              :loading="busy"
              @click="confirm"
              >确认并发起飞书审批</el-button
            ></template
          ><el-button
            v-else-if="row?.capabilities.can_resubmit"
            class="studio-primary"
            :loading="busy"
            @click="copyDraft"
            >复制修改重提</el-button
          >
        </div></template
      >
    </el-drawer>
    <ApprovalDetailDrawer
      v-if="detailTarget"
      :target="detailTarget"
      @close="detailTarget = undefined"
    />
  </div>
</template>
