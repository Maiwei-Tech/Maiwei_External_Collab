<script setup lang="ts">
import { useI18n } from "vue-i18n";
import MenuFold from "~icons/ri/menu-fold-fill";
import MenuUnfold from "~icons/ri/menu-unfold-fill";

interface Props {
  isActive?: boolean;
}

withDefaults(defineProps<Props>(), {
  isActive: false
});

const { t } = useI18n();

const emit = defineEmits<{
  (e: "toggleClick"): void;
}>();

const toggleClick = () => {
  emit("toggleClick");
};
</script>

<template>
  <!-- 本组件仅在手机端渲染（lay-navbar/index.vue 的 v-if="device === 'mobile'"），
       故「菜单」文字无需再加断点包裹：桌面端根本不会渲染到它。
       加文字的依据见 NN/g《Beyond the Hamburger》——汉堡图标旁加文字可提升可发现性。 -->
  <div
    class="hamburger-toggle navbar-bg-hover mr-1"
    :title="
      isActive ? t('buttons.pureClickCollapse') : t('buttons.pureClickExpand')
    "
    @click="toggleClick"
  >
    <IconifyIconOffline
      :icon="isActive ? MenuFold : MenuUnfold"
      class="hamburger-toggle__icon"
    />
    <span class="hamburger-toggle__label">菜单</span>
  </div>
</template>

<style lang="scss" scoped>
.hamburger-toggle {
  display: flex;
  gap: 6px;
  align-items: center;
  justify-content: center;

  /* 命中区：横向 ≥44px 达标；纵向受父级 .navbar{height:40px;overflow:hidden} 限制，
     只能吃满 40px（见交付说明中的 findings） */
  min-width: 44px;
  height: 100%;
  padding: 0 10px;
  color: var(--ink-body);

  /* 控件圆角 ~10px，与 navbar 内 .set-icon / .el-dropdown-link 取值一致 */
  border-radius: calc(var(--radius-lg) + 2px);
  transition:
    color 0.15s ease-out,
    background 0.15s ease-out;

  &:hover {
    color: var(--ink-strong);
    background: color-mix(in srgb, var(--brand-600) 5%, transparent);
  }
}

.hamburger-toggle__icon {
  flex: none;
}

.hamburger-toggle__label {
  /* 可点击文字硬底线 ≥13px */
  font-size: 13.5px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
}
</style>
