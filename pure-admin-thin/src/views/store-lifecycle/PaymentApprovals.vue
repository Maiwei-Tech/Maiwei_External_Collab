<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import SectionCard from "@/components/portal/SectionCard.vue";
import StatusBadge from "@/components/portal/StatusBadge.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import {
  getApprovalLinks,
  linkShopApproval,
  previewPaymentApproval,
  refreshApprovalLink,
  type PaymentApprovalPreview,
  type ApprovalDetailTarget,
  type Shop
} from "@/api/store-lifecycle";
import { approvalTime, errorText, label, tone } from "./shared";
import ApprovalDetailDrawer from "./ApprovalDetailDrawer.vue";

const props = defineProps<{ shop: Shop; actionsOnly?: boolean }>();
const emit = defineEmits<{ changed: [] }>();
const detailTarget = ref<ApprovalDetailTarget>();
const canLink = computed(
  () => !!(props.shop.capabilities?.manage && props.shop.capabilities.finance)
);
const links = ref<Awaited<ReturnType<typeof getApprovalLinks>>["items"]>([]);
const loading = ref(false);
const error = ref("");
const dialog = ref(false);
const reference = ref("");
const preview = ref<PaymentApprovalPreview>();
const busy = ref(false);
const saving = ref(false);
const refreshing = ref("");
const formError = ref("");
let request = 0;
let expiry: ReturnType<typeof setTimeout>;
let expiresAt = 0;

function invalidate() {
  ++request;
  clearTimeout(expiry);
  expiresAt = 0;
  preview.value = undefined;
  busy.value = false;
  formError.value = "";
}
watch(reference, invalidate, { flush: "sync" });
onBeforeUnmount(invalidate);
async function load() {
  if (props.actionsOnly) return;
  loading.value = true;
  error.value = "";
  try {
    links.value = (await getApprovalLinks(props.shop.id)).items.filter(
      link => link.flow_type === "PAYMENT"
    );
  } catch (e) {
    links.value = [];
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}
watch(() => props.shop.id, load, { immediate: true });
function open() {
  reference.value = "";
  invalidate();
  dialog.value = true;
}
async function read() {
  if (!canLink.value || !reference.value.trim() || busy.value || saving.value)
    return;
  invalidate();
  const current = request;
  busy.value = true;
  try {
    const response = await previewPaymentApproval(
      props.shop.id,
      reference.value.trim()
    );
    if (current !== request) return;
    if (
      !response.rows?.length ||
      !response.selection_token ||
      !(response.expires_in > 0)
    ) {
      formError.value = "这张审批未找到可关联到本店的业务明细，请核对原单。";
      return;
    }
    preview.value = response;
    expiresAt = Date.now() + response.expires_in * 1000;
    expiry = setTimeout(() => {
      invalidate();
      formError.value = "明细核对已过期，请重新读取。";
    }, response.expires_in * 1000);
  } catch (e) {
    if (current === request) formError.value = errorText(e);
  } finally {
    if (current === request) busy.value = false;
  }
}
async function save() {
  const verified = preview.value;
  if (!canLink.value || !verified || saving.value) return;
  if (Date.now() >= expiresAt) {
    invalidate();
    formError.value = "明细核对已过期，请重新读取。";
    return;
  }
  saving.value = true;
  try {
    await linkShopApproval(props.shop.id, {
      flow_type: "PAYMENT",
      instance_code: verified.instance_code,
      selection_token: verified.selection_token,
      allocation_note: "已核对原单中归属本店的业务明细"
    });
    dialog.value = false;
    ElMessage.success("已关联本店付款明细");
    emit("changed");
    await load();
  } catch (e) {
    invalidate();
    formError.value = errorText(e);
  } finally {
    saving.value = false;
  }
}
async function refresh(id: string) {
  if (!canLink.value || refreshing.value) return;
  refreshing.value = id;
  try {
    await refreshApprovalLink(props.shop.id, id);
    await load();
  } catch (e) {
    error.value = errorText(e);
  } finally {
    refreshing.value = "";
  }
}
</script>
<template>
  <el-button v-if="actionsOnly && canLink" class="studio-ghost" @click="open"
    >关联遗漏付款</el-button
  >
  <SectionCard
    v-if="!actionsOnly"
    title="已有飞书付款申请"
    subtitle="仅展示原单中归属本店的申请金额。实际付款以财务记录为准。"
    flush
  >
    <template #extra>
      <el-button v-if="canLink" class="studio-ghost" @click="open"
        >关联已有付款申请</el-button
      >
    </template>
    <NoticeBar
      v-if="error"
      title="付款审批读取失败"
      :description="error"
      tone="danger"
    >
      <template #actions
        ><el-button class="studio-ghost" @click="load"
          >重试</el-button
        ></template
      >
    </NoticeBar>
    <div v-loading="loading" :inert="loading">
      <article v-for="item in links" :key="item.id" class="sl-list-row">
        <div class="sl-actions">
          <strong>付款申请</strong>
          <StatusBadge :tone="tone(item.status)">{{
            item.status === "PENDING" ? "审批中" : label(item.status)
          }}</StatusBadge>
          <span class="sl-muted"
            >最近同步 {{ approvalTime(item.synced_at) }}</span
          >
          <button
            class="sl-row-action"
            @click="
              detailTarget = {
                flow: 'PAYMENT',
                code: item.instance_code,
                shopId: shop.id
              }
            "
          >
            查看审批详情
          </button>
          <el-button
            v-if="canLink"
            class="studio-ghost"
            :loading="refreshing === item.id"
            :disabled="!!refreshing"
            @click="refresh(item.id)"
            >同步审批状态</el-button
          >
        </div>
        <p v-if="item.sync_error_message" class="sl-error">
          {{ item.sync_error_message }}
        </p>
        <p v-for="row in item.payment_rows" :key="row.row_number">
          第 {{ row.row_number }} 行 · {{ row.site_text }} · {{ row.purpose }} ·
          申请金额 <strong>{{ row.amount }} {{ row.currency }}</strong>
        </p>
      </article>
      <p v-if="!links.length && !error" class="sl-empty">
        {{ loading ? "正在读取付款申请…" : "暂无数据" }}
      </p>
    </div>
  </SectionCard>
  <el-drawer
    v-model="dialog"
    :title="`关联已有付款申请 · ${shop.name}`"
    class="studio-drawer"
    size="min(540px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!saving"
    :close-on-press-escape="!saving"
    :show-close="!saving"
    @close="invalidate"
  >
    <div class="store-lifecycle sl-stack">
      <el-form label-position="top" @submit.prevent="read">
        <el-form-item label="飞书付款申请链接或实例编码" required>
          <el-input
            v-model="reference"
            :disabled="saving"
            placeholder="粘贴已有付款申请的分享链接或实例编码"
            maxlength="128"
          />
        </el-form-item>
        <el-button
          class="studio-ghost"
          :disabled="!reference.trim() || saving"
          :loading="busy"
          @click="read"
          >读取本店付款明细</el-button
        >
      </el-form>
      <p v-if="formError" class="sl-error" role="alert">{{ formError }}</p>
      <template v-if="preview">
        <strong>本次关联 {{ preview.rows.length }} 条本店明细</strong>
        <div
          v-for="row in preview.rows"
          :key="row.row_number"
          class="sl-list-row"
        >
          <strong>第 {{ row.row_number }} 行 · {{ row.purpose }}</strong>
          <p>
            业务归属 {{ row.site_text }} · 申请金额 {{ row.amount }}
            {{ row.currency }}
          </p>
        </div>
      </template>
    </div>
    <template #footer>
      <el-button class="studio-ghost" :disabled="saving" @click="dialog = false"
        >取消</el-button
      >
      <el-button
        class="studio-primary"
        :disabled="!preview || busy"
        :loading="saving"
        @click="save"
        >确认关联本店明细</el-button
      >
    </template>
  </el-drawer>
  <ApprovalDetailDrawer
    v-if="detailTarget"
    :target="detailTarget"
    @close="detailTarget = undefined"
  />
</template>
