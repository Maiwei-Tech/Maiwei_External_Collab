<script setup lang="ts">
/**
 * 列表进出 · 动效件 ④ · STYLE.md §5.10
 * 包在 v-for 外面:加进来的淡入上浮,拿走的原地淡出,后面的项滑过来补位。
 *   <MotionList class="my-grid" appear>
 *     <div v-for="x in list" :key="x.id">…</div>
 *   </MotionList>
 * - 子元素必须有稳定的 key;class / ref 落在渲染出来的容器元素上(tag,默认 div)。
 * - appear:第一次渲染也逐个进场,数据刚到时用;一次最多错开 8 项(每项 stagger 毫秒)。
 * - 50 行以上的长表别用:每次更新都要量所有行的位置。
 * 过渡类(motion-list-*)在 style/motion.scss,基于 Vue 自带的 TransitionGroup,不加依赖。
 */
defineOptions({ name: "MotionList" });

const props = withDefaults(
  defineProps<{
    tag?: string;
    /** 进场时相邻两项错开的毫秒数 */
    stagger?: number;
    appear?: boolean;
  }>(),
  { tag: "div", stagger: 30, appear: false }
);

// 同一轮渲染里进场的项依次编号,下一轮重新从 0 数
let entering = 0;
function onBeforeEnter(el: Element) {
  (el as HTMLElement).style.transitionDelay =
    Math.min(entering++, 8) * props.stagger + "ms";
  queueMicrotask(() => {
    entering = 0;
  });
}
function clearDelay(el: Element) {
  (el as HTMLElement).style.transitionDelay = "";
}
// 离场的项先钉在原位(脱离文档流后不会跳到容器左上角),后面的项才能立刻补位
function onBeforeLeave(el: Element) {
  const node = el as HTMLElement;
  const { offsetLeft, offsetTop, offsetWidth, offsetHeight } = node;
  node.style.left = offsetLeft + "px";
  node.style.top = offsetTop + "px";
  node.style.width = offsetWidth + "px";
  node.style.height = offsetHeight + "px";
}
</script>

<template>
  <TransitionGroup
    :tag="tag"
    name="motion-list"
    :appear="appear"
    class="motion-list-host"
    @before-enter="onBeforeEnter"
    @after-enter="clearDelay"
    @enter-cancelled="clearDelay"
    @before-leave="onBeforeLeave"
  >
    <slot />
  </TransitionGroup>
</template>
