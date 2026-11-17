<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import { markMessageRead, type MyMessage } from "@/api/message";
import { useNotices } from "@/composables/useNotices";

const visible = ref(false);
const msg = ref<MyMessage | null>(null);
let marked = false;
const { popupMessage, refresh } = useNotices();

watch(
  popupMessage,
  data => {
    if (visible.value || !data?.id) return;
    msg.value = data;
    marked = false;
    visible.value = true;
  },
  { immediate: true }
);

const blocks = computed(() => {
  const text = msg.value?.content ?? "";
  const out: Array<
    | { type: "item"; text: string }
    | { type: "para"; text: string }
    | { type: "image"; urls: string[] }
  > = [];
  let imgs: { type: "image"; urls: string[] } | null = null;
  for (const raw of text.split(/\r?\n/)) {
    const l = raw.trim();
    if (!l) continue;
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

const localProductImage = usePublicImageDisplay(() => visible.value ? blocks.value.flatMap(block => block.type === "image" ? block.urls : []) : []);
const dateText = computed(() => {
  const d = msg.value?.created_at;
  if (!d) return "";
  try {
    return new Date(d).toLocaleDateString("zh-CN");
  } catch {
    return "";
  }
});

async function onClose() {
  if (marked || !msg.value) return;
  marked = true;
  try {
    await markMessageRead(msg.value.id);
  } catch {
    /* Mark-read failure should not block closing the modal. */
  }
  popupMessage.value = null;
  await refresh();
}
</script>

<template>
  <el-dialog
    v-model="visible"
    class="mp-dialog"
    width="460px"
    align-center
    append-to-body
    :show-close="false"
    :close-on-click-modal="false"
    @close="onClose"
  >
    <template #header>
      <div class="mp-head">
        <span class="mp-mark">
          <IconifyIconOffline icon="ri/mail-line" />
        </span>
        <div class="mp-head-text">
          <h3 class="mp-title">{{ msg?.title }}</h3>
          <div class="mp-meta">
            <span class="mp-from"
              >发件人 · {{ msg?.sender_name || "系统" }}</span
            >
            <span v-if="dateText" class="mp-date">{{ dateText }}</span>
          </div>
        </div>
      </div>
    </template>

    <div class="mp-body">
      <template v-for="(b, i) in blocks" :key="i">
        <div v-if="b.type === 'image'" class="mp-imgs">
          <el-image
            v-for="(u, j) in b.urls"
            :key="j"
            :src="localProductImage(u, true)"
            :preview-src-list="b.urls.map(url => localProductImage(url))"
            :initial-index="j"
            fit="cover"
            preview-teleported
            :hide-on-click-modal="true"
            class="mp-thumb"
          />
        </div>
        <div v-else-if="b.type === 'item'" class="mp-item">
          <span class="mp-dot" />
          <span>{{ b.text }}</span>
        </div>
        <p v-else class="mp-para">{{ b.text }}</p>
      </template>
    </div>

    <template #footer>
      <button class="mp-btn" type="button" @click="visible = false">
        我知道了
      </button>
    </template>
  </el-dialog>
</template>

<style scoped lang="scss">
.mp-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}
.mp-mark {
  flex: 0 0 auto;
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 12px;
  background: color-mix(in srgb, var(--brand-600) 12%, var(--surface-panel));
  color: var(--brand-600);
  font-size: 20px;
}
.mp-title {
  margin: 2px 0 0;
  color: var(--ink-strong);
  font-size: 17px;
  font-weight: 600;
  letter-spacing: -0.01em;
}
.mp-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 5px;
}
.mp-from {
  font-size: 12px;
  font-weight: 600;
  color: var(--brand-600);
  padding: 1px 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--brand-600) 12%, transparent);
}
.mp-date {
  font-size: 12.5px;
  color: var(--ink-muted);
}
.mp-body {
  max-height: 52vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.mp-item {
  display: flex;
  align-items: flex-start;
  gap: 9px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--ink-body);
}
.mp-dot {
  flex: 0 0 auto;
  width: 6px;
  height: 6px;
  margin-top: 8px;
  border-radius: 999px;
  background: var(--brand-600);
}
.mp-para {
  margin: 0;
  font-size: 14px;
  line-height: 1.65;
  color: var(--ink-body);
}
.mp-imgs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 2px;
}
.mp-thumb {
  width: 72px;
  height: 72px;
  border-radius: 8px;
  cursor: zoom-in;
  border: 1px solid var(--el-border-color-lighter);
}
.mp-btn {
  min-width: 96px;
  height: 36px;
  padding: 0 18px;
  border: none;
  border-radius: 10px;
  background: var(--brand-600);
  color: var(--ink-0);
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease-out;
}
.mp-btn:hover {
  background: color-mix(in srgb, var(--brand-600) 88%, black);
}
</style>

<style lang="scss">
.mp-dialog.el-dialog {
  border-radius: 18px;
  overflow: hidden;
  box-shadow: 0 24px 60px rgb(10 14 20 / 18%);
}
.mp-dialog .el-dialog__header {
  margin: 0;
  padding: 22px 24px 0;
}
.mp-dialog .el-dialog__body {
  padding: 16px 24px 6px;
}
.mp-dialog .el-dialog__footer {
  padding: 10px 24px 22px;
  text-align: right;
}
</style>
