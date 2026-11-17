<script setup lang="ts">
import type { CalendarEvent } from "@/api/company-calendar";
import {
  EVENT_COUNTRIES,
  EVENT_KINDS,
  EVENT_DATE_STATUSES,
  eventDateLabel
} from "./calendarEvents";
withDefaults(
  defineProps<{
    events: CalendarEvent[];
    activeDate?: string;
    manage?: boolean;
    deleting?: number | null;
  }>(),
  { activeDate: "", manage: false, deleting: null }
);
defineEmits<{ edit: [event: CalendarEvent]; remove: [event: CalendarEvent] }>();
</script>
<template>
  <ul class="event-list">
    <li
      v-for="event in events"
      :key="event.id"
      class="event-row"
      :class="{
        'event-on-selected':
          activeDate &&
          event.start_date &&
          event.start_date <= activeDate &&
          event.end_date &&
          event.end_date >= activeDate
      }"
      :data-event-id="event.id"
    >
      <div class="event-row-main">
        <div class="event-title-line">
          <span class="event-country">{{
            EVENT_COUNTRIES[event.country]
          }}</span>
          <strong>{{ event.title }}</strong>
          <span class="event-type">{{ EVENT_KINDS[event.kind] }}</span>
        </div>
        <p class="event-date">
          {{ eventDateLabel(event) }}
          <span
            :class="{ 'event-pending': event.date_status !== 'confirmed' }"
            >{{ EVENT_DATE_STATUSES[event.date_status] }}</span
          >
        </p>
        <p v-if="event.timing_note">{{ event.timing_note }}</p>
        <p v-if="event.product_tags">商品方向：{{ event.product_tags }}</p>
        <details
          v-if="event.description || event.source_url || manage"
          class="event-details"
        >
          <summary>说明与来源</summary>
          <p v-if="event.description">{{ event.description }}</p>
          <p v-if="event.source_url">
            <a
              :href="event.source_url"
              target="_blank"
              rel="noopener noreferrer"
              >查看来源</a
            ><span v-if="event.reviewed_on">
              · 核对于 {{ event.reviewed_on }}</span
            >
          </p>
          <p v-if="manage">
            最后修改：{{ event.updated_by_name || "—" }} ·
            {{ event.updated_at?.slice(0, 16).replace("T", " ") }}
          </p>
        </details>
      </div>
      <div v-if="manage" class="event-actions">
        <el-button
          link
          :disabled="deleting !== null"
          @click="$emit('edit', event)"
          >编辑</el-button
        >
        <el-button
          link
          type="danger"
          :loading="deleting === event.id"
          :disabled="deleting !== null"
          @click="$emit('remove', event)"
          >删除</el-button
        >
      </div>
    </li>
  </ul>
</template>
<style scoped>
.event-row p,
.event-details {
  color: var(--ink-muted);
  font-size: var(--text-reading);
  line-height: 1.6;
}
.event-list {
  padding: 0;
  margin: 0;
  list-style: none;
}
.event-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 0;
  border-top: 1px solid var(--line);
}
.event-row-main {
  min-width: 0;
  overflow-wrap: anywhere;
}
.event-title-line {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  font-size: var(--text-base);
  color: var(--ink-strong);
}
.event-country,
.event-type {
  font-size: var(--text-reading);
  color: var(--ink-muted);
}
.event-row p {
  margin: 4px 0;
}
.event-date {
  color: var(--ink-body) !important;
}
.event-date span {
  margin-left: 8px;
  color: var(--ink-muted);
}
.event-date .event-pending {
  color: var(--warning-ink);
}
.event-on-selected .event-title-line strong {
  color: var(--brand-ink);
}
.event-details summary {
  cursor: pointer;
  width: fit-content;
}
.event-details a {
  color: var(--brand-ink);
}
.event-actions {
  display: flex;
  flex: none;
}

@media (max-width: 600px) {
  .event-row {
    flex-direction: column;
    gap: 4px;
  }
}
</style>
