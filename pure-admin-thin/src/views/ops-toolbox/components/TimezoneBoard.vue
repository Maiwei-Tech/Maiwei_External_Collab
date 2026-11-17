<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { ZONES, CHINA_ZONE, zoneClock } from "../logic/timezone";
import GlobeView from "./GlobeView.vue";

const now = ref<Date>(new Date());
let timer: number | undefined;

onMounted(() => {
  timer = window.setInterval(() => {
    now.value = new Date();
  }, 1000);
});

onUnmounted(() => {
  if (timer) window.clearInterval(timer);
});

const rows = computed(() =>
  ZONES.map(z => {
    const clock = zoneClock(z.id, now.value);
    return {
      def: z,
      isChina: z.id === CHINA_ZONE,
      clock,
      // 当前时刻在 0–24h 上的百分比,给刻度条的「现在」标记定位
      nowPct: ((clock.hour + clock.minute / 60) / 24) * 100
    };
  })
);

const partLabel: Record<string, string> = {
  day: "白天",
  evening: "傍晚",
  night: "夜间"
};

/** 点卡片 → 地球定位到该城市;再点同一张取消 */
const focusedId = ref<string | null>(null);
function toggleFocus(id: string) {
  focusedId.value = focusedId.value === id ? null : id;
}
</script>

<template>
  <div class="tz">
    <div class="tz-left">
      <GlobeView
        :now="now"
        :focused-id="focusedId"
        @release="focusedId = null"
        @select="toggleFocus"
      />
    </div>

    <div class="tz-right">
      <div class="tz-legend">
        <span class="tz-legend-item"
          ><i class="dot ok" /> 当地 9:00–18:00,适合联络</span
        >
        <span class="tz-legend-item"><i class="dot off" /> 非工作时段</span>
        <span class="tz-legend-note">时差以中国为参照 · 含夏令时,实时刷新</span>
      </div>

      <div class="tz-grid">
        <div
          v-for="r in rows"
          :key="r.def.id"
          class="tz-card"
          :class="{
            china: r.isChina,
            contact: r.clock.contactable && !r.isChina,
            night: r.clock.partOfDay === 'night',
            focused: focusedId === r.def.id
          }"
          role="button"
          tabindex="0"
          @click="toggleFocus(r.def.id)"
          @keydown.enter="toggleFocus(r.def.id)"
        >
          <div class="tz-card-top">
            <div class="tz-place">
              <span class="city">{{ r.def.city }}</span>
              <span class="region">{{ r.def.region }}</span>
            </div>
            <span v-if="r.isChina" class="tz-offset base">参照</span>
            <span v-else class="tz-offset">{{ r.clock.offsetText }}</span>
          </div>

          <div class="tz-time">
            <strong>{{ r.clock.timeText }}</strong>
            <span class="part" :class="r.clock.partOfDay">{{
              partLabel[r.clock.partOfDay]
            }}</span>
          </div>

          <div
            class="tz-bar"
            :title="`当地 ${r.clock.timeText} · 工作时段 9:00–18:00`"
          >
            <span class="tz-bar-work" />
            <span class="tz-bar-now" :style="{ left: r.nowPct + '%' }" />
          </div>

          <div class="tz-card-bottom">
            <span class="date">{{ r.clock.dateText }}</span>
            <span
              v-if="!r.isChina"
              class="status"
              :class="{ ok: r.clock.contactable }"
            >
              <i class="dot" :class="r.clock.contactable ? 'ok' : 'off'" />
              {{ r.clock.contactable ? "可联络" : "勿扰" }}
            </span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped lang="scss">
.tz {
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr);
  gap: 16px 22px;
  align-items: stretch;
}

.tz-left {
  display: flex;
  justify-content: center;
  padding-top: 2px;
}

.tz-right {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

@media (max-width: 900px) {
  .tz {
    grid-template-columns: 1fr;
  }
}

.tz-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  align-items: center;
  font-size: var(--text-xs);
  color: var(--ink-muted);
}

.tz-legend-item {
  display: inline-flex;
  gap: 5px;
  align-items: center;
}

.tz-legend-note {
  margin-left: auto;
  color: var(--ink-ghost);
}

.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;

  &.ok {
    background: var(--success);
  }

  &.off {
    background: var(--ink-ghost);
  }
}

.tz-grid {
  display: grid;
  flex: 1; /* 撑满右列高度,与左侧地球齐平,消除卡片下方空白 */
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-auto-rows: 1fr;
  gap: 12px;
}

@media (max-width: 560px) {
  .tz-grid {
    grid-template-columns: 1fr;
  }
}

.tz-card {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 9px;
  padding: 13px 15px;
  cursor: pointer;
  background: var(--surface-panel);
  border: 1px solid var(--line);
  border-radius: 12px; /* Apple HIG 风格圆角 */
  transition:
    border-color 0.16s,
    box-shadow 0.16s,
    transform 0.16s;

  &:hover {
    transform: translateY(-2px);
    border-color: color-mix(in srgb, var(--brand-600) 40%, var(--line));
    box-shadow: 0 4px 16px color-mix(in srgb, var(--ink-900) 8%, transparent);
  }

  &:focus-visible {
    outline: none;
    border-color: var(--brand-600);
  }

  &.china {
    background: color-mix(in srgb, var(--brand-600) 7%, var(--surface-panel));
    border-color: color-mix(in srgb, var(--brand-600) 34%, var(--line));
  }

  &.contact {
    border-color: color-mix(in srgb, var(--success) 40%, var(--line));
  }

  &.night:not(.china) {
    background: var(--surface-sunken);
  }

  &.focused {
    border-color: var(--brand-600);
    box-shadow: 0 0 0 1px var(--brand-600) inset;
  }
}

.tz-card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
}

.tz-place {
  display: flex;
  flex-direction: column;
  gap: 1px;

  .city {
    color: var(--ink-strong);
    font-size: var(--text-base);
    font-weight: 700;
  }

  .region {
    color: var(--ink-faint);
    font-size: var(--text-xs);
  }
}

.tz-offset {
  padding: 2px 7px;
  color: var(--ink-muted);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 600;
  background: var(--surface-sunken);
  border-radius: 6px;

  &.base {
    color: var(--brand-600);
    background: color-mix(in srgb, var(--brand-600) 12%, var(--surface-panel));
  }
}

.tz-time {
  display: flex;
  gap: 8px;
  align-items: baseline;

  strong {
    color: var(--ink-strong);
    font-family: var(--font-mono);
    font-size: 24px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    line-height: 1;
    letter-spacing: 0.5px;
  }

  .part {
    font-size: var(--text-xs);
    color: var(--ink-faint);

    &.day {
      color: var(--warning);
    }

    &.night {
      color: var(--ink-ghost);
    }
  }
}

/* 24h 工作时段刻度条:绿色 = 当地 9:00–18:00,细针 = 当前时刻 */
.tz-bar {
  position: relative;
  height: 5px;
  background: var(--surface-sunken);
  border: 1px solid var(--line);
  border-radius: 3px;
}

.tz-bar-work {
  position: absolute;
  inset: 0;
  left: 37.5%;
  width: 37.5%;
  background: color-mix(in srgb, var(--success) 40%, transparent);
  border-radius: 2px;
}

.tz-bar-now {
  position: absolute;
  top: -2px;
  bottom: -2px;
  width: 2px;
  margin-left: -1px;
  background: var(--ink-strong);
  border-radius: 2px;
}

.tz-card-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;

  .date {
    color: var(--ink-muted);
    font-family: var(--font-mono);
    font-size: var(--text-xs);
  }
}

.status {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--ink-faint);

  &.ok {
    color: var(--success);
  }
}
</style>
