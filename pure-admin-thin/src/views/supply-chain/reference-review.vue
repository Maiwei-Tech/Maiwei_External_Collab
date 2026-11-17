<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { Refresh } from "@element-plus/icons-vue";
import {
  decideReferenceReview,
  getReferenceReview,
  type ReferenceReviewDetail
} from "@/api/supply-chain";
import PageHeader from "@/components/portal/PageHeader.vue";
import SectionCard from "@/components/portal/SectionCard.vue";
import FactList from "@/components/portal/FactList.vue";
import FactItem from "@/components/portal/FactItem.vue";
import EmptyState from "@/components/portal/EmptyState.vue";
import NoticeBar from "@/components/portal/NoticeBar.vue";
import AssetImage from "./AssetImage.vue";
import { errorMessage, RequestGate } from "./logic";

defineOptions({ name: "SupplyChainReferenceReview" });
const route = useRoute(),
  router = useRouter();
const detail = ref<ReferenceReviewDetail>();
const loading = ref(false),
  saving = ref(false),
  uncertain = ref(false);
const error = ref(""),
  note = ref("");
const gate = new RequestGate();
let alive = true;
const id = computed(() => Number(route.query.review));
const labels: Record<string, string> = {
  pending: "等待组长复核",
  approved: "组长已批准",
  rejected: "组长未批准",
  obsolete: "本轮复核已失效"
};
const title = computed(() =>
  detail.value
    ? labels[detail.value.status] || "待核对复核状态"
    : "加载复核资料"
);
const tone = computed(() =>
  detail.value?.status === "approved"
    ? "info"
    : detail.value?.status === "rejected"
      ? "danger"
      : "warning"
);
async function load() {
  const request = gate.begin();
  error.value = "";
  loading.value = true;
  try {
    if (!Number.isSafeInteger(id.value) || id.value < 1)
      throw new Error("复核编号无效，请从待办重新打开");
    const result = await getReferenceReview(id.value, request.signal);
    if (request.current()) {
      detail.value = result;
      uncertain.value = false;
    }
  } catch (e) {
    if (request.current()) error.value = errorMessage(e);
  } finally {
    if (request.current()) loading.value = false;
  }
}
async function decide(decision: "approve" | "reject") {
  const current = detail.value;
  if (
    !current?.can_decide ||
    current.id !== id.value ||
    saving.value ||
    loading.value ||
    uncertain.value
  )
    return;
  saving.value = true;
  error.value = "";
  try {
    const result = await decideReferenceReview(current.id, {
      version: current.version,
      task_version: current.task_version,
      decision,
      note: note.value.trim()
    });
    if (alive && id.value === current.id) {
      detail.value = result;
      note.value = "";
    }
  } catch (e) {
    if (alive && id.value === current.id) {
      const status = (e as { response?: { status?: number } }).response?.status;
      uncertain.value = !status || status >= 500;
      error.value = uncertain.value
        ? "审批提交结果尚未确认，请刷新核对后再操作。"
        : errorMessage(e);
      if (status === 409 || status === 403 || status === 404)
        uncertain.value = true;
    }
  } finally {
    if (alive) saving.value = false;
  }
}
watch(
  () => route.query.review,
  () => {
    detail.value = undefined;
    note.value = "";
    void load();
  },
  { immediate: true }
);
onBeforeUnmount(() => {
  alive = false;
  gate.cancel();
});
</script>

<template>
  <main class="supply-chain">
    <PageHeader
      title="类似产品组长复核"
      subtitle="核对本次商品与公司已有商品，再决定是否允许本次录入。"
    >
      <el-button
        class="studio-ghost"
        :icon="Refresh"
        :loading="loading"
        :disabled="saving"
        @click="load"
        >刷新状态</el-button
      >
      <el-button class="studio-ghost" @click="router.push('/todo-inbox/index')"
        >返回我的待办</el-button
      >
    </PageHeader>
    <NoticeBar v-if="error" tone="danger" :title="error" />
    <div
      v-if="loading && !detail"
      v-loading="true"
      class="sc-loading"
      aria-label="加载复核资料"
    />
    <template v-if="detail">
      <NoticeBar :tone="tone" :title="title">
        <span v-if="detail.status === 'pending'">{{
          detail.can_decide
            ? "批准后只放行本次同质化拦截，系统继续原录入任务；其余检查仍执行。"
            : "请等待当前组长审批；审批操作仅向有权限的组长开放。"
        }}</span>
        <span v-else-if="detail.status === 'approved'"
          >{{ detail.registration_message }}；最终录入结果以领星核验为准。</span
        >
        <span v-else-if="detail.status === 'rejected'"
          >本次继续保留拦截，可由原运营核对或修改资料后重新提交检查。</span
        >
        <span v-else
          >资料、任务版本或匹配依据已变化，请查看商品最新状态；此处不能继续批准。</span
        >
      </NoticeBar>
      <SectionCard class="sc-section" title="本次商品">
        <FactList>
          <FactItem label="SKU">{{ detail.sku }}</FactItem>
          <FactItem label="商品">{{ detail.product_name }}</FactItem>
          <FactItem label="申请人">{{ detail.requester_name }}</FactItem>
          <FactItem label="当前组长">{{
            detail.reviewer_names.join("、") ||
            "未匹配到在职组长，请维护员工部门，系统会自动更新待办。"
          }}</FactItem>
        </FactList>
        <div v-if="detail.image_asset_ids.length" class="sc-actions sc-section">
          <AssetImage
            v-for="aid in detail.image_asset_ids"
            :key="`${detail.id}:${aid}`"
            :asset-id="aid"
            :review-id="detail.id"
            :alt="`${detail.sku} 商品图片`"
          />
        </div>
      </SectionCard>
      <SectionCard
        v-if="detail.matches.length"
        class="sc-section"
        title="公司已有商品匹配依据"
      >
        <el-table :data="detail.matches" class="studio-table">
          <el-table-column prop="sku" label="已有商品 SKU" min-width="145" />
          <el-table-column prop="asin" label="ASIN" min-width="135" />
          <el-table-column prop="site" label="站点" min-width="75" />
          <el-table-column
            prop="owner_name"
            label="当前归属人员"
            min-width="120"
          />
        </el-table>
      </SectionCard>
      <SectionCard
        v-if="detail.can_decide"
        class="sc-section"
        title="审批本次录入"
      >
        <el-form label-position="top">
          <el-form-item label="说明（选填）">
            <el-input
              v-model="note"
              type="textarea"
              :rows="3"
              :maxlength="2000"
              :disabled="saving || loading"
              aria-label="复核说明（选填）"
              placeholder="可补充本次批准或不批准的说明"
            />
          </el-form-item>
        </el-form>
        <div class="sc-actions">
          <el-button
            class="studio-primary"
            :disabled="loading || saving || uncertain"
            :loading="saving"
            @click="decide('approve')"
            >批准并继续录入</el-button
          >
          <el-button
            class="studio-ghost"
            :disabled="loading || saving || uncertain"
            @click="decide('reject')"
            >不批准</el-button
          >
        </div>
      </SectionCard>
      <SectionCard
        v-if="detail.decided_at"
        class="sc-section"
        title="本次审批记录"
      >
        <FactList>
          <FactItem label="审批人">{{ detail.decided_by_name }}</FactItem>
          <FactItem label="审批时间">{{
            detail.decided_at.replace("T", " ")
          }}</FactItem>
          <FactItem label="说明">{{ detail.note || "未填写" }}</FactItem>
        </FactList>
      </SectionCard>
    </template>
    <EmptyState
      v-else-if="!loading"
      title="暂时无法查看复核"
      description="请核对待办是否仍属于本人，或刷新后重试。"
    />
  </main>
</template>

<style lang="scss" src="./supply-chain.scss" />
