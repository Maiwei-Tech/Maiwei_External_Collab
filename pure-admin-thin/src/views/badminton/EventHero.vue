<script setup lang="ts">
import { computed } from "vue";
import { Refresh } from "@element-plus/icons-vue";
import type { Tournament } from "@/api/badminton";
import {
  countdownText,
  deadlineLabel,
  matchCountdown,
  matchDateLabel
} from "./timing";

const props = defineProps<{
  timing?: Tournament["timing"];
  configured: boolean;
  finished?: boolean;
  open: boolean;
  secondsLeft: number | null;
  serverNow: number;
  loading: boolean;
  busy: boolean;
}>();
defineEmits<{ refresh: [] }>();
const base = `${import.meta.env.BASE_URL}badminton/`;
const status = computed(() =>
  props.finished
    ? "赛事已结束"
    : !props.configured
      ? "赛事准备中"
      : props.open
        ? "报名进行中"
        : props.secondsLeft === 0
          ? "报名已截止"
          : "报名已关闭"
);
const parts = computed(() => {
  const seconds = props.secondsLeft;
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds))
    return [];
  return [
    { value: Math.floor(seconds / 86400), unit: "天" },
    { value: Math.floor(seconds / 3600) % 24, unit: "时" },
    { value: Math.floor(seconds / 60) % 60, unit: "分" },
    { value: seconds % 60, unit: "秒" }
  ];
});
</script>

<template>
  <header class="event-masthead">
    <div class="event-brand">
      <img
        :src="`${base}maiwei-logo.png`"
        alt="MAIWEI 迈为科技"
        width="56"
        height="56"
      />
      <span
        ><strong>MAIWEI <b>迈为科技</b></strong
        ><small>第一届羽毛球赛</small></span
      >
    </div>
    <div class="masthead-actions">
      <span class="registration-status" :class="{ open }"
        ><i aria-hidden="true" />{{ status }}</span
      >
      <el-tooltip content="刷新赛事信息">
        <el-button
          circle
          :icon="Refresh"
          aria-label="刷新赛事信息"
          :loading="loading"
          :disabled="busy"
          @click="$emit('refresh')"
        />
      </el-tooltip>
    </div>
  </header>
  <section class="event-hero" aria-label="赛事信息">
    <img
      class="court-photo"
      :src="`${base}court-glass-banner.png`"
      alt="蓝色羽毛球拍与白色羽毛球置于绿色球场"
      fetchpriority="high"
      width="2172"
      height="724"
    />
    <div class="hero-content">
      <p class="hero-edition">MAIWEI BADMINTON · 2026</p>
      <h1>迈为科技<br />第一届羽毛球赛</h1>
      <p class="hero-motto">迈开阔步，顺势而为</p>
      <div v-if="finished" class="hero-countdowns">
        <div class="registration-countdown">
          <span class="countdown-label">精彩定格 · 感谢参与</span>
          <strong class="countdown-closed">赛事已结束</strong>
          <p v-if="timing">{{ matchDateLabel(timing.match_date) }}</p>
        </div>
      </div>
      <div v-else-if="timing" class="hero-countdowns">
        <div class="registration-countdown">
          <span class="countdown-label">{{
            secondsLeft === 0 ? "报名已截止" : "距离报名截止"
          }}</span>
          <div
            v-if="parts.length && (!configured || open) && secondsLeft !== 0"
            class="countdown-digits"
            role="timer"
            aria-live="off"
            :aria-label="countdownText(secondsLeft)"
          >
            <span v-for="part in parts" :key="part.unit"
              ><b>{{ String(part.value).padStart(2, "0") }}</b
              ><small>{{ part.unit }}</small></span
            >
          </div>
          <strong v-else class="countdown-closed">{{
            secondsLeft === 0
              ? "期待球场相见"
              : configured && !open
                ? "报名已提前关闭"
                : "时间待同步"
          }}</strong>
          <p>{{ deadlineLabel(timing.registration_deadline) }} · 北京时间</p>
        </div>
        <div class="match-countdown">
          <span class="countdown-label"
            >距离比赛日 <span class="tentative-label">暂定</span></span
          >
          <strong>{{ matchCountdown(timing.match_date, serverNow) }}</strong>
          <p>{{ matchDateLabel(timing.match_date) }}</p>
        </div>
      </div>
    </div>
  </section>
</template>
