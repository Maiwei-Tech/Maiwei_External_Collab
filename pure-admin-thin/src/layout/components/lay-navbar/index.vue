<script setup lang="ts">
import { computed, toRaw } from "vue";
import { useRoute } from "vue-router";
import { transformI18n } from "@/plugins/i18n";
import { useRenderIcon } from "@/components/ReIcon/src/hooks";
import { useNav } from "@/layout/hooks/useNav";
import LaySearch from "../lay-search/index.vue";
import LayNotice from "../lay-notice/index.vue";
import LayImpersonate from "../lay-impersonate/index.vue";
import LayNavMix from "../lay-sidebar/NavMix.vue";
import { useTranslationLang } from "@/layout/hooks/useTranslationLang";
import LaySidebarFullScreen from "../lay-sidebar/components/SidebarFullScreen.vue";
import LaySidebarBreadCrumb from "../lay-sidebar/components/SidebarBreadCrumb.vue";

import LogoutCircleRLine from "~icons/ri/logout-circle-r-line";
import LockPasswordLine from "~icons/ri/lock-password-line";
import Setting from "~icons/ri/settings-3-line";

const {
  layout,
  device,
  logout,
  toChangePassword,
  onPanel,
  username,
  userAvatar,
  avatarsStyle
} = useNav();

const { t } = useTranslationLang();

/** 手机端顶栏左侧显示当前页名。
 *
 * 两个作用:一是补上「我在哪一页」—— 底栏只高亮用户自选的 3 个 tab,从抽屉进的页面
 * 在外壳上没有任何位置指示;二是内嵌 H5(收货/质检)不再画自己的头之后,标题由这里统一提供。 */
const route = useRoute();
const pageTitle = computed(() => transformI18n(route.meta?.title) || "");

/** 页名旁的图标 —— 用菜单同一份 meta.icon,与抽屉里的图标对得上。
 *
 * 加它是因为:内嵌 H5(收货登记 / 质检工作台)不再画自己的头之后,两页只剩这一行
 * 标题可供区分,而它们的正文都是「黑色扫码框 + 输入框」,本来就长得像。
 * 图标(ep:goods / ep:circle-check)比文字更快被扫到,是一眼分辨的主要依据。 */
const pageIcon = computed(() => toRaw(route.meta?.icon));
</script>

<template>
  <div class="navbar">
    <!-- 手机端不再出汉堡:底栏已常驻,「菜单」固定在右下角(拇指区)。
         左上角是单手握持时最难够到的位置,且与底栏那格是同一个动作,留着就是重复。
         注:LaySidebarTopCollapse 组件本身保留(桌面/mix 布局将来可能复用)。 -->

    <!-- 手机端:当前页图标 + 页名,填上汉堡移走后的左侧空位。
         图标是区分两个内嵌 H5(收货登记 / 质检工作台)的主要依据 —— 它们正文长得几乎一样。 -->
    <span
      v-if="device === 'mobile' && pageTitle"
      class="mobile-page-title"
      :title="pageTitle"
    >
      <component
        :is="useRenderIcon(pageIcon)"
        v-if="pageIcon"
        class="mobile-page-icon"
      />
      <span class="mobile-page-text">{{ pageTitle }}</span>
    </span>

    <LaySidebarBreadCrumb
      v-if="layout !== 'mix' && device !== 'mobile'"
      class="breadcrumb-container"
    />

    <LayNavMix v-if="layout === 'mix'" />

    <div v-if="layout === 'vertical'" class="vertical-header-right">
      <!-- 菜单搜索 -->
      <LaySearch id="header-search" />
      <!-- 全屏 -->
      <LaySidebarFullScreen id="full-screen" />
      <!-- 消息通知 -->
      <LayNotice id="header-notice" />
      <!-- 以员工视角查看(仅管理员;退出由底部横幅负责) -->
      <LayImpersonate />
      <!-- 用户菜单:修改密码 / 退出登录 -->
      <el-dropdown trigger="click">
        <span class="el-dropdown-link navbar-bg-hover select-none">
          <img :src="userAvatar" :style="avatarsStyle" />
          <p v-if="username" class="dark:text-white">{{ username }}</p>
        </span>
        <template #dropdown>
          <el-dropdown-menu class="logout">
            <el-dropdown-item @click="toChangePassword">
              <IconifyIconOffline
                :icon="LockPasswordLine"
                style="margin: 5px"
              />
              修改密码
            </el-dropdown-item>
            <el-dropdown-item @click="logout">
              <IconifyIconOffline
                :icon="LogoutCircleRLine"
                style="margin: 5px"
              />
              {{ t("buttons.pureLoginOut") }}
            </el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <span
        class="set-icon navbar-bg-hover"
        :title="t('buttons.pureOpenSystemSet')"
        @click="onPanel"
      >
        <IconifyIconOffline :icon="Setting" />
      </span>
    </div>
  </div>
</template>

<style lang="scss" scoped>
.navbar {
  display: flex;
  align-items: center;
  width: 100%;
  height: 40px;
  overflow: hidden;
  background: color-mix(in srgb, var(--surface-panel) 94%, var(--surface-base));
  border: 1px solid color-mix(in srgb, var(--line) 84%, transparent);
  border-radius: calc(var(--radius-lg) + 6px);
  box-shadow:
    inset 0 1px 0 var(--studio-topline),
    0 6px 18px color-mix(in srgb, var(--ink-900) 4%, transparent);

  .vertical-header-right {
    display: flex;
    gap: 2px;
    align-items: center;
    justify-content: flex-end;
    min-width: 280px;
    height: 100%;
    padding-right: 5px;
    margin-left: auto;
    color: var(--ink-body);

    .el-dropdown-link {
      display: flex;
      align-items: center;
      justify-content: space-around;
      height: 30px;
      padding: 5px 9px;
      color: var(--ink-body);
      cursor: pointer;
      border-radius: calc(var(--radius-lg) + 2px);
      transition:
        color 0.15s ease-out,
        background 0.15s ease-out;

      &:hover {
        color: var(--ink-strong);
        background: color-mix(in srgb, var(--brand-600) 5%, transparent);
      }

      p {
        font-size: 14px;
      }

      img {
        width: 22px;
        height: 22px;
        border-radius: 50%;
      }
    }
  }

  .breadcrumb-container {
    float: left;
    margin-left: 14px;
    font-size: 14px;
    font-weight: 500;
  }

  :deep(.search-container),
  :deep(.fullscreen-icon),
  :deep(.dropdown-badge),
  .set-icon {
    width: 34px;
    height: 30px;
    color: var(--ink-body);
    border-radius: calc(var(--radius-lg) + 2px);
    transition:
      color 0.15s ease-out,
      background 0.15s ease-out;

    &:hover {
      color: var(--ink-strong);
      background: color-mix(in srgb, var(--brand-600) 5%, transparent);
    }
  }

  :deep(.search-container),
  :deep(.dropdown-badge) {
    padding: 0 !important;
  }
}

.logout {
  width: 120px;

  ::v-deep(.el-dropdown-menu__item) {
    display: inline-flex;
    flex-wrap: wrap;
    min-width: 100%;
  }
}

/* 手机端顶栏做减法（等价 max-width:760px，与 layout/index.vue 的 ResizeObserver 阈值对齐）。
 *
 * 起因（历史，留作记录）：.navbar 是 overflow:hidden，右侧 .vertical-header-right
 * 又有 min-width:280px 硬底。390px 屏上「汉堡+菜单(约84px) + 右侧实际(约290px)
 * ≈ 374px > 可用 366px」→ 溢出被裁，表现为左侧汉堡被切掉、用户名被 flex 挤成两行。
 * 因为是 hidden 裁剪而非撑开文档，scrollWidth === innerWidth 这类「零横向溢出」
 * 检查照样通过，查不出来。汉堡后来整个移到了底栏，左侧改放当前页名。
 *
 * 砍掉的两项在手机上本就无意义：全屏（浏览器已全屏）、系统设置面板（切 vertical/
 * horizontal/mix 布局是桌面概念，且该面板自身高度按 100vh 算）。用户名只隐藏文字、
 * 保留头像——名字在点开的下拉里仍可见，退出入口不受影响。 */
@media (width <= 760px) {
  .navbar {
    /* 当前页「图标 + 页名」:占据左侧剩余空间,过长省略;
       右侧控件靠 margin-left:auto 仍然贴右。
       17px/600 而非更小 —— 内嵌 H5 不再画自己的头之后,这行是收货登记与质检工作台
       唯一的区分处,太小会看不清(STYLE.md §2.2 页内标题 14-18px)。 */
    .mobile-page-title {
      display: flex;
      flex: 1;
      gap: 6px;
      align-items: center;
      min-width: 0;
      padding-left: 14px;
      font-size: 17px;
      font-weight: 600;
      color: var(--ink-strong);
    }

    .mobile-page-icon {
      flex: none;
      width: 19px;
      height: 19px;
      color: var(--brand-600);
    }

    .mobile-page-text {
      min-width: 0;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .vertical-header-right {
      min-width: 0;
      padding-right: 2px;
    }

    /* 保留：搜索、消息通知、头像下拉（退出） */
    #full-screen,
    .set-icon {
      display: none;
    }

    /* 显示用户名、隐藏头像 —— 与桌面端相反,是有意为之:
       本系统不提供自定义头像,所有人的头像都是同一个公司 logo,零信息量;
       真正能区分「当前登录的是谁」的只有名字。窄屏上二选一时留名字。 */
    .el-dropdown-link {
      padding: 5px 4px;

      img {
        display: none;
      }

      p {
        max-width: 96px;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
    }
  }
}
</style>
