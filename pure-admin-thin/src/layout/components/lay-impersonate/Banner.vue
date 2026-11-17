<script setup lang="ts">
/**
 * 视角(impersonation)常驻横幅 —— 进入视角后整站底部固定显示,是退出视角的唯一入口。
 * 始终挂在 layout 根,onMounted 向后端查 status 判定是否显示(跨刷新存活)。
 */
import { onMounted } from "vue";
import { ElMessage } from "element-plus";
import { useImpersonationStoreHook } from "@/store/modules/impersonation";

defineOptions({ name: "ImpersonateBanner" });

const imp = useImpersonationStoreHook();

onMounted(() => {
  if (!imp.loaded) imp.refresh();
});

async function exit() {
  try {
    await imp.stop();
  } catch {
    ElMessage.error("退出视角失败,请重试");
  }
}
</script>

<template>
  <div v-if="imp.active" class="imp-banner">
    <span class="imp-banner-dot" />
    <span class="imp-banner-text">
      正在以「<b>{{ imp.targetName }}</b
      >」的身份浏览并操作 · 动作真实生效并记录到你名下
    </span>
    <button type="button" class="imp-banner-exit" @click="exit">
      退出视角
    </button>
  </div>
</template>

<style scoped lang="scss">
/* 固定底部告警条:刻意用固定的琥珀色(不随主题变),确保「正在 act-as」无法被忽视。 */
.imp-banner {
  position: fixed;
  right: 0;
  bottom: 0;
  left: 0;
  z-index: 3000;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 36px;
  padding: 6px 18px;
  background: var(--warning);
  color: #231900;
  font-size: 13.5px;
  font-weight: 500;
  box-shadow: 0 -4px 16px color-mix(in srgb, #000 18%, transparent);
}
.imp-banner-dot {
  flex-shrink: 0;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #231900;
  animation: imp-blink 1.4s ease-in-out infinite;
}
@keyframes imp-blink {
  0%,
  100% {
    opacity: 1;
  }
  50% {
    opacity: 0.3;
  }
}
.imp-banner-text {
  flex: 1;
  min-width: 0;
  line-height: 1.4;
  b {
    font-weight: 700;
  }
}
.imp-banner-exit {
  flex-shrink: 0;
  padding: 5px 14px;
  font-size: 13px;
  font-weight: 600;
  color: #231900;
  cursor: pointer;
  background: color-mix(in srgb, #fff 36%, transparent);
  border: 1px solid color-mix(in srgb, #231900 36%, transparent);
  border-radius: var(--radius-md);
  transition:
    background 0.15s ease-out,
    border-color 0.15s ease-out;

  &:hover {
    background: color-mix(in srgb, #fff 60%, transparent);
    border-color: #231900;
  }
}
</style>
