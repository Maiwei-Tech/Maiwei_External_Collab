<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import { emitter } from "@/utils/mitt";
import { isAllEmpty } from "@pureadmin/utils";
import { useAppStoreHook } from "@/store/modules/app";
import { usePermissionStoreHook } from "@/store/modules/permission";
import LayBottomSheet from "../lay-bottom-sheet/index.vue";
import LaySidebarItem from "../lay-sidebar/components/SidebarItem.vue";
import LayoutBottomLine from "~icons/ri/layout-bottom-2-line";

/**
 * 手机端菜单 —— 底部弹层形态。
 *
 * 不复用 NavVertical:那是桌面侧边栏,带折叠态 / mix 布局 / hover 飞出 tooltip
 * 等一整套手机上用不到(甚至有害,触屏没有 hover)的逻辑。此前把它改造成底部面板,
 * 结果是两边互相迁就 —— 桌面的折叠宽度规则反过来把弹层压成 54px 就是一例。
 * 这里只保留手机真正需要的:一棵按 ACL 下发的菜单树 + 一个自定义入口。
 */

defineOptions({ name: "LayMobileMenu" });

const route = useRoute();
const appStore = useAppStoreHook();

const open = computed({
  get: () => appStore.sidebar.opened,
  set: v => {
    if (v !== appStore.sidebar.opened) appStore.toggleSideBar();
  }
});

const menus = computed(() => usePermissionStoreHook().wholeMenus);

const defaultActive = computed(() =>
  !isAllEmpty(route.meta?.activePath)
    ? (route.meta.activePath as string)
    : route.path
);
</script>

<template>
  <LayBottomSheet v-model="open">
    <template #default="{ dismiss }">
      <el-menu
        unique-opened
        mode="vertical"
        class="mm-menu outer-most select-none"
        :collapse="false"
        :collapse-transition="false"
        :default-active="defaultActive"
        @select="dismiss()"
      >
        <LaySidebarItem
          v-for="r in menus"
          :key="r.path"
          :item="r"
          :base-path="r.path"
          class="outer-most select-none"
        />
      </el-menu>

      <!-- 自定义底部导航入口:用户来菜单里找设置是很自然的路径;
           长按底栏只是快捷方式,不可发现,不能只靠它。
           必须 sticky 钉在弹层底部 —— 它是插槽里的最后一项,不钉住就会跟着菜单
           一起滚,菜单项一多就沉到列表尽头,等于藏起来了。 -->
      <button
        type="button"
        class="mm-edit"
        @click="
          dismiss();
          emitter.emit('openMobileNavPicker');
        "
      >
        <IconifyIconOffline :icon="LayoutBottomLine" />
        <span>自定义底部导航</span>
      </button>
    </template>
  </LayBottomSheet>
</template>

<style scoped>
.mm-menu {
  background: transparent;
  border: none;
}

/* Element Plus 的子菜单仍会走 ElCollapseTransition（上面的
   collapse-transition 只控制整棵菜单折叠）。iOS WebKit 在 overflow 滚动容器中
   偶发不触发 transitionend，导致 is-opened 已切换、箭头已旋转，但内联
   max-height/display 仍停在收起态。手机菜单不需要这段高度动画，直接以 EP 的
   is-opened 状态作为唯一显示依据。只作用于本弹层，不影响桌面侧栏。 */
.mm-menu :deep(.el-sub-menu.is-opened > .el-menu--inline) {
  display: block !important;
  height: auto !important;
  max-height: none !important;
  overflow: visible !important;
}

.mm-menu :deep(.el-sub-menu:not(.is-opened) > .el-menu--inline) {
  display: none !important;
}

/* sticky 钉在弹层底部:菜单再长也始终可见,且正好落在拇指区。
   背景必须是实色 —— 它浮在滚动内容之上,透明会看到菜单项从底下穿过去。 */
.mm-edit {
  position: sticky;
  bottom: 0;
  z-index: 1;
  display: flex;
  gap: 8px;
  align-items: center;
  justify-content: center;
  width: 100%;

  /* 命中区 ≥44px */
  min-height: 50px;
  font-size: 13.5px;
  color: var(--ink-muted);
  cursor: pointer;
  background: var(--surface-panel);
  border: none;
  border-top: 1px solid color-mix(in srgb, var(--line) 84%, transparent);
}
</style>
