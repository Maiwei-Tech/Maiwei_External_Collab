<script setup lang="ts">
import { computed, markRaw, ref } from "vue";
import CurrencyConverter from "./components/CurrencyConverter.vue";
import UnitConverter from "./components/UnitConverter.vue";
import VolumetricWeight from "./components/VolumetricWeight.vue";
import TimezoneBoard from "./components/TimezoneBoard.vue";

defineOptions({ name: "OpsToolbox" });

const TOOLS = [
  {
    key: "currency",
    label: "汇率换算",
    desc: "一种货币 → 同屏换多币种",
    comp: markRaw(CurrencyConverter)
  },
  {
    key: "unit",
    label: "单位换算",
    desc: "长度 / 重量 / 温度 / 体积 互换",
    comp: markRaw(UnitConverter)
  },
  {
    key: "volumetric",
    label: "体积重",
    desc: "体积重 vs 实重 → 计费重",
    comp: markRaw(VolumetricWeight)
  },
  {
    key: "timezone",
    label: "时区对照",
    desc: "各市场当前时间 · 可联络时段",
    comp: markRaw(TimezoneBoard)
  }
] as const;

const TAB_KEY = "ops-toolbox.tab";

function readTab(): string {
  if (typeof window === "undefined") return "currency";
  const v = window.localStorage.getItem(TAB_KEY);
  return v && TOOLS.some(t => t.key === v) ? v : "currency";
}

const active = ref<string>(readTab());

const activeTool = computed(
  () => TOOLS.find(t => t.key === active.value) ?? TOOLS[0]
);

// 时区工具有地球,需要更多宽度 → 面板单独放宽,其它工具仍收窄居中
const isWide = computed(() => activeTool.value.key === "timezone");

function selectTool(key: string) {
  active.value = key;
  if (typeof window !== "undefined") window.localStorage.setItem(TAB_KEY, key);
}
</script>

<template>
  <div class="otb-page">
    <!-- 工具切换条 -->
    <div class="otb-bar">
      <div class="otb-tabs" role="tablist" aria-label="运营工具">
        <button
          v-for="t in TOOLS"
          :key="t.key"
          type="button"
          class="otb-tab"
          :class="{ active: active === t.key }"
          @click="selectTool(t.key)"
        >
          {{ t.label }}
        </button>
      </div>
      <span class="otb-desc">{{ activeTool.desc }}</span>
    </div>

    <!-- 工具主体 -->
    <div class="otb-body" :class="{ wide: isWide }">
      <KeepAlive>
        <component :is="activeTool.comp" />
      </KeepAlive>
    </div>
  </div>
</template>

<style scoped lang="scss">
.otb-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.otb-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
  align-items: center;
  justify-content: center; /* 选项卡居中,与居中内容同轴 */
}

.otb-tabs {
  display: inline-flex;
  gap: 2px;
  padding: 3px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: 12px; /* Apple HIG 风格圆角 */
}

.otb-tab {
  min-height: 34px;
  padding: 6px 20px;
  color: var(--ink-muted);
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 9px;
  transition:
    color 0.16s,
    background 0.16s,
    box-shadow 0.16s;

  &:hover {
    color: var(--ink-strong);
  }

  &.active {
    color: var(--brand-600);
    background: var(--surface-panel);
    box-shadow: 0 1px 4px color-mix(in srgb, var(--ink-900) 10%, transparent);
  }
}

.otb-desc {
  color: var(--ink-faint);
  font-size: var(--text-sm);
}

.otb-body {
  align-self: center; /* 面板限宽居中,与选项卡同轴,收掉满宽空荡 */
  width: 100%;
  max-width: 760px;
  padding: 18px 20px;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 16px; /* Apple HIG 风格圆角 */
}

/* 时区工具:放宽面板给地球更多空间 */
.otb-body.wide {
  max-width: 1160px;
}

@media (max-width: 720px) {
  .otb-tabs {
    width: 100%;
  }

  .otb-tab {
    flex: 1;
    padding: 7px 8px;
  }
}
</style>
