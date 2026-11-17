<script setup lang="ts">
import { getTopMenu } from "@/router/utils";
import { useNav } from "@/layout/hooks/useNav";

defineProps({
  collapse: Boolean
});

const { title, getLogo } = useNav();
</script>

<template>
  <div class="sidebar-logo-container" :class="{ collapses: collapse }">
    <transition name="sidebarLogoFade">
      <router-link
        v-if="collapse"
        key="collapse"
        :title="title"
        class="sidebar-logo-link compact"
        :to="getTopMenu()?.path ?? '/'"
      >
        <span class="sidebar-mark">
          <img :src="getLogo()" alt="logo" />
        </span>
      </router-link>
      <router-link
        v-else
        key="expand"
        :title="title"
        class="sidebar-logo-link"
        :to="getTopMenu()?.path ?? '/'"
      >
        <span class="sidebar-mark">
          <img :src="getLogo()" alt="logo" />
        </span>
        <span class="sidebar-title">{{ title }}</span>
      </router-link>
    </transition>
  </div>
</template>

<style lang="scss" scoped>
.sidebar-logo-container {
  position: relative;
  width: 100%;
  height: 56px;
  overflow: hidden;
  border-bottom: 1px solid color-mix(in srgb, var(--line) 78%, transparent);

  /* 收起态:只显示 logo,文字完全隐藏 */
  &.collapses {
    .sidebar-logo-link {
      padding-left: 0;
      justify-content: center;
    }
  }

  .sidebar-logo-link {
    display: flex;
    flex-wrap: nowrap;
    align-items: center;
    height: 100%;
    padding: 0 14px;
    gap: 11px;

    &.compact {
      padding: 0;
    }

    .sidebar-mark {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 32px;
      height: 32px;
      flex-shrink: 0;
      border: 1px solid color-mix(in srgb, var(--brand-600) 18%, var(--line));
      border-radius: calc(var(--radius-lg) + 8px);
      background: color-mix(in srgb, var(--brand-600) 8%, var(--surface-panel));
      box-shadow: 0 10px 22px
        color-mix(in srgb, var(--brand-600) 10%, transparent);
    }

    img {
      display: block;
      height: 22px;
      width: 22px;
      flex-shrink: 0;
    }

    .sidebar-title {
      display: inline-flex;
      align-items: center;
      flex-direction: column;
      justify-content: center;
      margin: 0;
      overflow: hidden;
      font-family: var(--font-sans);
      font-size: 14px;
      font-weight: 600;
      letter-spacing: 0.12em;
      color: var(--ink-strong);
      white-space: nowrap;
      text-transform: uppercase;
      line-height: 1.1;

      &::after {
        content: "INTERNAL PORTAL";
        margin-top: 3px;
        font-family: var(--font-mono);
        font-size: 8px;
        font-weight: 500;
        letter-spacing: 0.2em;
        color: var(--brand-600);
        text-transform: uppercase;
      }
    }
  }
}
</style>
