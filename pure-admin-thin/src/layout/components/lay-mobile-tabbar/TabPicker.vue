<script setup lang="ts">
import { ref, computed, watch } from "vue";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import LayBottomSheet from "../lay-bottom-sheet/index.vue";
import { useMobileNav, MAX_TABS } from "./useMobileNav";

const visible = defineModel<boolean>({ required: true });

const { dests, tabs, save } = useMobileNav();

/** 草稿:打开时从当前生效的 tab 初始化,取消则丢弃。 */
const draft = ref<string[]>([]);

watch(visible, open => {
  if (open) draft.value = tabs.value.map(t => t.path);
});

const full = computed(() => draft.value.length >= MAX_TABS);

function toggle(path: string) {
  const i = draft.value.indexOf(path);
  if (i > -1) draft.value.splice(i, 1);
  else if (!full.value) draft.value.push(path);
}

async function confirm(dismiss: () => void) {
  dismiss(); // 先走收起动画,不要等网络
  await save(draft.value);
}
</script>

<template>
  <LayBottomSheet v-model="visible">
    <template #default="{ dismiss }">
      <div class="tp">
        <div class="tp-head">
          <div>
            <h3>自定义底部导航</h3>
            <p>
              选 {{ MAX_TABS }} 个常用页面放到底部,其余仍可从「菜单」进入。
              <span class="tp-count"
                >已选 {{ draft.length }}/{{ MAX_TABS }}</span
              >
            </p>
          </div>
        </div>

        <div class="tp-list">
          <template v-for="d in dests" :key="d.path">
            <button
              type="button"
              class="tp-item"
              :class="{ on: draft.includes(d.path), sub: d.depth > 0 }"
              :disabled="full && !draft.includes(d.path)"
              @click="toggle(d.path)"
            >
              <component
                :is="useRenderIcon(d.icon)"
                v-if="d.icon"
                class="tp-icon"
              />
              <span class="tp-title">{{ d.title }}</span>
              <!-- 父菜单可以钉,点击时浮出子项而不是直接跳页,这里先说清楚 -->
              <span v-if="d.group" class="tp-hint">{{
                `${d.children?.length ?? 0} 项`
              }}</span>
              <span class="tp-mark">{{
                draft.includes(d.path) ? draft.indexOf(d.path) + 1 : ""
              }}</span>
            </button>
          </template>
        </div>

        <div class="tp-foot">
          <button type="button" class="tp-btn" @click="dismiss()">取消</button>
          <button
            type="button"
            class="tp-btn primary"
            @click="confirm(dismiss)"
          >
            保存
          </button>
        </div>
      </div>
    </template>
  </LayBottomSheet>
</template>

<style scoped>
/* 外壳(滚动 / 安全区 / 圆角 / 手柄)由 LayBottomSheet 提供,这里只排内容 */
.tp {
  display: flex;
  flex-direction: column;
  padding: 0 4px;
}

.tp-head {
  padding: 4px 4px 12px;
  border-bottom: 1px solid var(--line);
}

.tp-head h3 {
  margin: 0 0 4px;
  font-size: 17px;
  font-weight: 600;
  color: var(--ink-strong);
}

.tp-head p {
  margin: 0;
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--ink-muted);
}

.tp-count {
  margin-left: 6px;
  font-family: var(--font-mono);
  color: var(--brand-600);
}

.tp-list {
  padding: 8px 0;
}

.tp-item {
  display: flex;
  gap: 12px;
  align-items: center;
  width: 100%;
  min-height: 52px;
  padding: 0 12px;
  font-size: 15px;
  color: var(--ink-body);
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: none;
  border-radius: 12px;
}

.tp-item:disabled {
  opacity: 0.38;
}

/* 子页缩进,让「顶级菜单 → 其子页」的层级一眼可辨 */
.tp-item.sub {
  padding-left: 34px;
  font-size: 14px;
  color: var(--ink-muted);
}

/* 父菜单的「N 项」提示:钉上后点它浮出子项,不是直接跳页 */
.tp-hint {
  flex: none;
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--ink-faint);
}

.tp-item.on {
  color: var(--brand-600);
  background: color-mix(in srgb, var(--brand-600) 9%, transparent);
}

.tp-icon {
  flex: none;
  width: 20px;
  height: 20px;
}

.tp-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 选中序号 = 它在底部栏里的位置,让用户知道顺序 */
.tp-mark {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  font-family: var(--font-mono);
  font-size: 13px;
  color: var(--ink-0);
  background: var(--brand-600);
  border-radius: 50%;
}

.tp-item:not(.on) .tp-mark {
  background: transparent;
}

.tp-foot {
  position: sticky;
  bottom: 0;
  display: flex;
  gap: 10px;
  padding: 12px 0 4px;
  background: var(--surface-panel);
  border-top: 1px solid var(--line);
}

.tp-btn {
  flex: 1;
  min-height: 44px;
  font-size: 15px;
  color: var(--ink-body);
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 10px;
}

.tp-btn.primary {
  color: var(--ink-0);
  background: var(--brand-600);
  border-color: var(--brand-600);
}
</style>
