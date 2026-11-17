<template>
  <div class="am-page">
    <PageHeader
      title="公告 / 消息"
      :subtitle="
        active === 'ann'
          ? '更新公告：用户下次进门户时弹一次，已读后不再弹'
          : '站内消息：发给全员、指定部门或指定用户，可弹窗强提醒、同步飞书'
      "
      icon="ri/notification-3-line"
    >
      <SegmentedControl
        v-model="active"
        :options="TAB_OPTIONS"
        aria-label="公告或消息"
      />
    </PageHeader>

    <!-- 两边都一进页面就挂载、各自取数(和原来 el-tabs 一样),切换只切显隐;
         显示时重播「落定」(动效件 ①):display 从 none 恢复时 CSS 动画会重新开始 -->
    <Announcements v-show="active === 'ann'" class="motion-settle" />
    <Messages v-show="active === 'msg'" class="motion-settle" />
  </div>
</template>

<script setup lang="ts">
import { ref } from "vue";
import PageHeader from "@/components/portal/PageHeader.vue";
import SegmentedControl from "@/components/portal/SegmentedControl.vue";
import Announcements from "./announcements.vue";
import Messages from "./messages.vue";

defineOptions({ name: "PortalAdminAnnounceMessage" });

const active = ref<"ann" | "msg">("ann");

const TAB_OPTIONS = [
  { label: "发布公告", value: "ann" },
  { label: "消息发送", value: "msg" }
] as const;
</script>

<style scoped lang="scss">
/* 页面左右留白照员工管理页;两个子页不再各自带页边距 */
.am-page {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 0 20px 56px;
  color: var(--ink-body);
}
</style>
