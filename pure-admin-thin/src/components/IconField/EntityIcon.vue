<script setup lang="ts">
/**
 * 实体图标统一渲染:工具 / 看板 / 书签的 icon 字段可能是「上传图片」或「图标库 token(可带配色)」。
 * - 图片(data:/http/blob//)        -> <img>
 * - 图标库 token(ri/xxx[?c=&b=])   -> <IconifyIconOffline>(离线);带 b= 时整格染底色,c= 改图标色
 * - 都没有                          -> 默认插槽(各页自己的首字母兜底)
 *
 * 用法:<EntityIcon :icon="t.icon" img-class="xx" icon-class="yy"><span>兜底</span></EntityIcon>
 * 整格染色靠外层容器自带的 overflow:hidden 裁圆角,渲染点无需改。
 */
import { computed } from "vue";
import { usePublicImageDisplay } from "@/composables/usePublicImageDisplay";
import {
  isImageIcon,
  isEmojiIcon,
  emojiOf,
  parseIcon,
  fgCss,
  bgCss
} from "./iconValue";
import { PICKER_ICONS } from "@/components/ReIcon/src/pickerIcons";
import { OFFLINE_ICON_NAMES } from "@/components/ReIcon/src/offlineIcon";

// 能离线渲染的 token 全集(图标库 + offlineIcon 注册的)。不在集合里的旧 token 不渲染空白,回退首字母兜底。
const RENDERABLE = new Set<string>([...PICKER_ICONS, ...OFFLINE_ICON_NAMES]);

const props = withDefaults(
  defineProps<{
    icon?: string | null;
    alt?: string;
    imgClass?: string;
    iconClass?: string;
    /** 带底色时是否整格填满容器(默认 true,靠容器 overflow:hidden 裁圆角);内联场景传 false 用小色块 */
    fill?: boolean;
  }>(),
  { fill: true }
);

const localProductImage = usePublicImageDisplay(() => [props.icon]);
const isImg = computed(() => isImageIcon(props.icon));
const isEmoji = computed(() => isEmojiIcon(props.icon));
const emoji = computed(() => emojiOf(props.icon));
const parts = computed(() => parseIcon(props.icon));
// 只渲染能离线出图的 token;旧的未注册 token(如历史看板的 ep:data-line)回退到首字母兜底,不显示空白
const isToken = computed(
  () =>
    !!parts.value.token &&
    !isImg.value &&
    !isEmoji.value &&
    RENDERABLE.has(parts.value.token)
);

const bg = computed(() => bgCss(parts.value.bg));
const fg = computed(() => fgCss(parts.value.fg));
const hasChip = computed(() => !!bg.value);

const glyphStyle = computed(() => {
  const s: Record<string, string> = {};
  if (bg.value) {
    s.background = bg.value;
    // 有底色但没指定图标色时,给个深色兜底保证对比(底色都是浅 tint)
    s.color = fg.value || "var(--ink-strong)";
  } else if (fg.value) {
    s.color = fg.value;
  }
  return s;
});
</script>

<template>
  <img v-if="isImg" :src="localProductImage(icon as string, true)" :alt="alt || ''" :class="imgClass" />
  <span
    v-else-if="isEmoji"
    class="entity-glyph entity-emoji"
    :class="iconClass"
    >{{ emoji }}</span
  >
  <span
    v-else-if="isToken"
    class="entity-glyph"
    :class="[
      iconClass,
      hasChip ? (fill ? 'entity-glyph--fill' : 'entity-glyph--chip') : ''
    ]"
    :style="glyphStyle"
  >
    <IconifyIconOffline :icon="parts.token" />
  </span>
  <slot v-else />
</template>

<style scoped lang="scss">
.entity-glyph {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  line-height: 1;
}
/* emoji 字形:本身就是彩色字符,font-size 跟随调用方传入的 iconClass;比线性图标略放大更协调 */
.entity-emoji {
  font-size: 1.05em;
  font-style: normal;
  /* emoji 字体优先,避免被等宽/品牌字体替换 */
  font-family:
    "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif;
}
/* 整格染色:撑满外层容器,靠容器自带的 overflow:hidden 裁圆角(不自带圆角,避免露出容器底色的边角) */
.entity-glyph--fill {
  width: 100%;
  height: 100%;
}
/* 内联小色块(如管理列表 inline 容器):自适应大小 + 自带圆角 */
.entity-glyph--chip {
  box-sizing: border-box;
  padding: 0.2em;
  border-radius: 0.34em;
}
</style>
