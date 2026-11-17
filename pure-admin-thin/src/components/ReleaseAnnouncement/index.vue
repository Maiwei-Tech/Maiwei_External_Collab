<script setup lang="ts">
/** 登录后展示最新未读公告；关闭时记录已读，跨设备只弹一次。 */
import { defineAsyncComponent, onMounted, ref } from "vue";
import {
  getMyLatestAnnouncement,
  markAnnouncementRead,
  type Announcement
} from "@/api/portal";

const AnnouncementDialog = defineAsyncComponent(
  () => import("./AnnouncementDialog.vue")
);
const visible = ref(false);
const ann = ref<Announcement | null>(null);
let marked = false;

onMounted(async () => {
  try {
    const res: any = await getMyLatestAnnouncement();
    const data: Announcement | null = res?.data ?? res ?? null;
    if (data?.id) {
      ann.value = data;
      visible.value = true;
    }
  } catch {
    /* 公告请求失败不阻断门户。 */
  }
});

async function onClose() {
  if (marked || !ann.value) return;
  marked = true;
  try {
    await markAnnouncementRead(ann.value.id);
  } catch {
    /* 标记失败不阻断门户。 */
  }
}
</script>

<template>
  <AnnouncementDialog
    v-if="ann"
    v-model="visible"
    :announcement="ann"
    @close="onClose"
  />
</template>
