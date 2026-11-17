<script setup lang="ts">
import { useI18n } from "vue-i18n";
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { ref, computed, watch } from "vue";
import { useRouter } from "vue-router";
import { noticesData, type ListItem } from "./data";
import NoticeList from "./components/NoticeList.vue";
import BellIcon from "~icons/ep/bell";
import { useNotices } from "@/composables/useNotices";
import { markMessageRead, type MyMessage } from "@/api/message";
import { markDrawDevJobNotificationRead } from "@/api/prompt-gen";

const { t } = useI18n();
const router = useRouter();
const notices = ref(noticesData);
const activeKey = ref(noticesData[0]?.key);

// 接入通知:todo → 待办 tab(第三个),站内消息 → 消息 tab(第二个)
const {
  todoItems,
  messageItems,
  aiGenerationItems,
  messageUnread,
  aiGenerationUnread,
  refreshMessages
} = useNotices();
watch(
  aiGenerationItems,
  v => {
    if (notices.value[0]) notices.value[0].list = [...v];
  },
  { immediate: true, deep: true }
);
watch(
  todoItems,
  v => {
    if (notices.value[2]) notices.value[2].list = [...v];
  },
  { immediate: true, deep: true }
);
watch(
  messageItems,
  v => {
    if (notices.value[1]) notices.value[1].list = [...v];
  },
  { immediate: true, deep: true }
);

// 红角标 = 未读待办 + 未读消息(消息 tab 显示历史,但角标只计未读)
const noticesNum = computed(
  () => todoItems.value.length + messageUnread.value + aiGenerationUnread.value
);

// 有未读时自动切到对应 tab(优先消息,其次待办)
watch(noticesNum, n => {
  if (n > 0) {
    if (aiGenerationUnread.value > 0) activeKey.value = "1";
    else if (messageUnread.value > 0) activeKey.value = "2";
    else if (todoItems.value.length > 0) activeKey.value = "3";
  }
});

const getLabel = computed(
  () => item =>
    t(item.name) + (item.list.length > 0 ? `(${item.list.length})` : "")
);

// 点单条:普通 TODO 去待办页,发货审批去审批页,消息弹详情。
const detailVisible = ref(false);
const detailMsg = ref<MyMessage | null>(null);

async function onSelect(item: ListItem) {
  if (item?.type === "ai-generation" && item.payload?.job_id) {
    try {
      await markDrawDevJobNotificationRead(item.payload.job_id);
    } catch {
      /* Navigation still lets the user inspect the durable task. */
    }
    await refreshMessages();
    // 两个 tab 的任务列表各看各的,测试版任务必须落到测试版 tab,否则在列表里找不到这单。
    router.push({
      path: "/prompt-gen/index",
      query: {
        tab: item.payload.engine === "vnext" ? "drawdev_vnext" : "drawdev",
        panel: "generate",
        job: item.payload.job_id
      }
    });
    return;
  }
  if (item?.type === "shipping-approval") {
    router.push("/amz/shipping");
    return;
  }
  if (item?.type === "1") {
    router.push("/todo-inbox/index");
    return;
  }
  if (item?.type !== "2" || !item.payload) return;
  detailMsg.value = item.payload as MyMessage;
  detailVisible.value = true;
  if (!item.payload.is_read) {
    try {
      await markMessageRead(item.payload.id);
      await refreshMessages();
    } catch {
      /* 标记失败不阻断查看 */
    }
  }
}

// 仅识别系统生成的站内需求入口，不接受任意外部 URL。
const demandEntryPattern =
  /^需求入口：\/#\/digital-work\/index\?demand=([1-9]\d*)$/;
const clearanceEntryPattern =
  /^清仓方案入口：\/#\/clearance-plans\/index\?view=(ledger|todo)(&plan_state=unfilled)?$/;
const detailClearanceView = computed(() => {
  const matches = (detailMsg.value?.content.split(/\r?\n/) || [])
    .map(line => clearanceEntryPattern.exec(line.trim()))
    .filter(Boolean);
  return matches.length === 1
    ? { view: matches[0]![1], unfilled: !!matches[0]![2] }
    : null;
});
function openClearanceMessage() {
  if (!detailClearanceView.value) return;
  void router.push({
    path: "/clearance-plans/index",
    query: {
      view: detailClearanceView.value.view,
      ...(detailClearanceView.value.unfilled ? { plan_state: "unfilled" } : {})
    }
  });
  detailVisible.value = false;
}
const detailDemandId = computed(() => {
  const lines = detailMsg.value?.content.split(/\r?\n/) || [];
  const matches = lines
    .map(line => demandEntryPattern.exec(line.trim()))
    .filter(Boolean);
  return matches.length === 1 ? matches[0]![1] : null;
});
function openDemandMessage() {
  if (!detailDemandId.value) return;
  void router.push({
    path: "/digital-work/index",
    query: { demand: detailDemandId.value }
  });
  detailVisible.value = false;
}

const detailIncidentId = computed(() => {
  const matches = (detailMsg.value?.content.split(/\r?\n/) || [])
    .map(line =>
      /^紧急事项入口：\/#\/amz\/restock-workbench\?incident=([1-9]\d*)$/.exec(
        line.trim()
      )
    )
    .filter(Boolean);
  return matches.length === 1 ? matches[0]![1] : null;
});
function openIncidentMessage() {
  if (!detailIncidentId.value) return;
  void router.push({
    path: "/amz/restock-workbench",
    query: { incident: detailIncidentId.value }
  });
  detailVisible.value = false;
}

const detailBlocks = computed(() => {
  const text = detailMsg.value?.content ?? "";
  const out: Array<
    | { type: "item"; text: string }
    | { type: "para"; text: string }
    | { type: "image"; urls: string[] }
  > = [];
  let imgs: { type: "image"; urls: string[] } | null = null;
  for (const raw of text.split(/\r?\n/)) {
    const l = raw.trim();
    if (!l || demandEntryPattern.test(l) || clearanceEntryPattern.test(l))
      continue;
    const m = /^\[img\]\s*(\S+)/.exec(l);
    if (m) {
      if (!imgs) {
        imgs = { type: "image", urls: [] };
        out.push(imgs);
      }
      imgs.urls.push(m[1]);
      continue;
    }
    imgs = null;
    if (/^[-•·]\s*/.test(l))
      out.push({ type: "item", text: l.replace(/^[-•·]\s*/, "") });
    else out.push({ type: "para", text: l });
  }
  return out;
});

const localProductImage = usePublicImageDisplay(() =>
  detailVisible.value
    ? detailBlocks.value.flatMap(block =>
        block.type === "image" ? block.urls : []
      )
    : []
);
const detailDate = computed(() => {
  const d = detailMsg.value?.created_at;
  if (!d) return "";
  try {
    return new Date(d).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return "";
  }
});
</script>

<template>
  <el-dropdown trigger="click" placement="bottom-end">
    <span
      :class="[
        'dropdown-badge',
        'navbar-bg-hover',
        'select-none',
        Number(noticesNum) !== 0 && 'mr-[10px]'
      ]"
    >
      <el-badge :value="Number(noticesNum) === 0 ? '' : noticesNum" :max="99">
        <span class="header-notice-icon">
          <IconifyIconOffline :icon="BellIcon" />
        </span>
      </el-badge>
    </span>
    <template #dropdown>
      <el-dropdown-menu>
        <el-tabs
          v-model="activeKey"
          :stretch="true"
          class="dropdown-tabs"
          :style="{ width: notices.length === 0 ? '200px' : '330px' }"
        >
          <el-empty
            v-if="notices.length === 0"
            :description="t('status.pureNoMessage')"
            :image-size="60"
          />
          <span v-else>
            <template v-for="item in notices" :key="item.key">
              <el-tab-pane :label="getLabel(item)" :name="`${item.key}`">
                <el-scrollbar max-height="330px">
                  <div class="noticeList-container">
                    <NoticeList
                      :list="item.list"
                      :emptyText="item.emptyText"
                      @select="onSelect"
                    />
                  </div>
                </el-scrollbar>
              </el-tab-pane>
            </template>
          </span>
        </el-tabs>
      </el-dropdown-menu>
    </template>
  </el-dropdown>

  <!-- 消息详情:点铃铛里任意一条消息(含已读历史)弹出看全文 -->
  <el-dialog
    v-model="detailVisible"
    :title="detailMsg?.title"
    width="460px"
    align-center
    append-to-body
  >
    <div
      style="
        display: flex;
        align-items: center;
        gap: 8px;
        margin: -6px 0 12px;
        font-size: 12.5px;
      "
    >
      <span
        style="
          color: var(--el-color-primary);
          background: var(--el-color-primary-light-9);
          padding: 1px 8px;
          border-radius: 999px;
        "
        >发件人 · {{ detailMsg?.sender_name || "系统" }}</span
      >
      <span style="color: var(--el-text-color-secondary)">{{
        detailDate
      }}</span>
    </div>
    <div style="display: flex; flex-direction: column; gap: 8px">
      <template v-for="(b, i) in detailBlocks" :key="i">
        <div
          v-if="b.type === 'image'"
          style="display: flex; flex-wrap: wrap; gap: 8px; margin-top: 2px"
        >
          <el-image
            v-for="(u, j) in b.urls"
            :key="j"
            :src="localProductImage(u, true)"
            :preview-src-list="b.urls.map(url => localProductImage(url))"
            :initial-index="j"
            fit="cover"
            preview-teleported
            :hide-on-click-modal="true"
            style="
              width: 72px;
              height: 72px;
              border-radius: 8px;
              cursor: zoom-in;
              border: 1px solid var(--el-border-color-lighter);
            "
          />
        </div>
        <div
          v-else-if="b.type === 'item'"
          style="
            display: flex;
            align-items: flex-start;
            gap: 8px;
            font-size: 14px;
            line-height: 1.6;
            color: var(--el-text-color-regular);
          "
        >
          <span
            style="
              flex: 0 0 auto;
              width: 6px;
              height: 6px;
              margin-top: 8px;
              border-radius: 999px;
              background: var(--el-color-primary);
            "
          />
          <span>{{ b.text }}</span>
        </div>
        <p
          v-else
          style="
            margin: 0;
            font-size: 14px;
            line-height: 1.65;
            color: var(--el-text-color-regular);
          "
        >
          {{ b.text }}
        </p>
      </template>
    </div>
    <template
      v-if="detailDemandId || detailIncidentId || detailClearanceView"
      #footer
    >
      <el-button v-if="detailDemandId" type="primary" @click="openDemandMessage"
        >打开需求</el-button
      >
      <el-button
        v-else-if="detailIncidentId"
        type="primary"
        @click="openIncidentMessage"
        >打开紧急事项</el-button
      >
      <el-button v-else type="primary" @click="openClearanceMessage"
        >前往填写方案</el-button
      >
    </template>
  </el-dialog>
</template>

<style lang="scss" scoped>
.dropdown-badge {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 48px;
  cursor: pointer;

  .header-notice-icon {
    font-size: 18px;
  }
}

.dropdown-tabs {
  .noticeList-container {
    padding: 15px 24px 0;
  }

  :deep(.el-tabs__header) {
    margin: 0;
  }

  :deep(.el-tabs__nav-wrap)::after {
    height: 1px;
  }

  :deep(.el-tabs__nav-wrap) {
    padding: 0 36px;
  }
}
</style>
