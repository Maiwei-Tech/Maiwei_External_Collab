<script setup lang="ts">
import { computed } from "vue";
import type { ListingCopyContent } from "@/api/ops-terminal";
import { readableListingText } from "../listing-text";

const props = withDefaults(defineProps<{ copy: ListingCopyContent; showNotes?: boolean }>(), { showNotes: true });
const translation = computed(() => props.copy.translationCn);
const translated = computed(() => translation.value?.status === "translated");
</script>

<template>
  <dl class="listing-copy-content">
    <p
      v-if="translation && showNotes"
      :class="['translation-note', { unavailable: !translated }]"
    >
      {{ translation.note }}
    </p>
    <div>
      <dt>标题</dt>
      <dd>
        <p class="language-line">
          <span class="language-label">EN</span>
          <span>{{
            readableListingText(copy.title) || "此来源未提供标题"
          }}</span>
        </p>
        <p v-if="translated && translation?.title" class="language-line cn">
          <span class="language-label">中文</span>
          <span>{{ readableListingText(translation.title) }}</span>
        </p>
      </dd>
    </div>
    <div>
      <dt>商品亮点</dt>
      <dd>
        <div
          v-for="(highlight, index) in copy.itemHighlights"
          :key="index"
          class="copy-pair"
        >
          <p class="language-line">
            <span class="language-label">EN</span>
            <span>{{ readableListingText(highlight) }}</span>
          </p>
          <p
            v-if="translated && translation?.itemHighlights[index]"
            class="language-line cn"
          >
            <span class="language-label">中文</span>
            <span>{{
              readableListingText(translation.itemHighlights[index])
            }}</span>
          </p>
        </div>
        <span v-if="!copy.itemHighlights?.length">此来源未提供商品亮点</span>
      </dd>
    </div>
    <div>
      <dt>五点描述</dt>
      <dd>
        <ol v-if="copy.bullets?.length">
          <li v-for="(bullet, index) in copy.bullets" :key="index">
            <p class="language-line">
              <span class="language-label">EN</span>
              <span>{{ readableListingText(bullet) }}</span>
            </p>
            <p
              v-if="translated && translation?.bullets[index]"
              class="language-line cn"
            >
              <span class="language-label">中文</span>
              <span>{{ readableListingText(translation.bullets[index]) }}</span>
            </p>
          </li>
        </ol>
        <span v-else>此来源未提供五点描述</span>
      </dd>
    </div>
    <div>
      <dt>商品描述</dt>
      <dd>
        <p class="language-line">
          <span class="language-label">EN</span>
          <span>{{
            readableListingText(copy.description) || "此来源未提供商品描述"
          }}</span>
        </p>
        <p
          v-if="translated && translation?.description"
          class="language-line cn"
        >
          <span class="language-label">中文</span>
          <span>{{ readableListingText(translation.description) }}</span>
        </p>
      </dd>
    </div>
    <div>
      <dt>后台搜索词</dt>
      <dd>
        {{ copy.searchTerms || "此来源未提供后台搜索词" }}
        <small v-if="copy.searchTerms && showNotes" class="search-note">
          检索词集合保持英文，不作逐词翻译。
        </small>
      </dd>
    </div>
  </dl>
</template>

<style scoped lang="scss">
.listing-copy-content {
  margin: 0;
  font-family: var(--font-sans);
  font-size: var(--text-base);
  line-height: 1.7;

  > div {
    display: grid;
    grid-template-columns: 100px minmax(0, 1fr);
    gap: 16px;
    padding: 14px 0;
    border-bottom: 1px solid var(--line);
  }

  .translation-note {
    padding: 10px 12px;
    margin: 0;
    color: var(--ink-body);
    background: color-mix(in srgb, var(--success) 7%, transparent);
    border-left: 3px solid var(--success);

    &.unavailable {
      background: color-mix(in srgb, var(--warning) 7%, transparent);
      border-left-color: var(--warning);
    }
  }

  dt {
    color: var(--ink-muted);
  }

  dd {
    min-width: 0;
    margin: 0;
    color: var(--ink-strong);
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }

  p {
    margin: 0;
  }

  .language-line {
    display: grid;
    grid-template-columns: 42px minmax(0, 1fr);
    gap: 10px;
    align-items: start;

    &.cn {
      padding-top: 8px;
      margin-top: 8px;
      color: var(--ink-body);
      border-top: 1px dashed var(--line);
    }
  }

  .language-label {
    padding-top: 1px;
    font-family: var(--font-sans);
    font-size: 13px;
    color: var(--ink-muted);
  }

  .copy-pair + .copy-pair {
    padding-top: 10px;
    margin-top: 10px;
    border-top: 1px solid var(--line);
  }

  .search-note {
    display: block;
    margin-top: 6px;
    font-size: 13.5px;
    color: var(--ink-muted);
  }

  ol {
    padding-left: 22px;
    margin: 0;
  }

  li + li {
    margin-top: 10px;
  }
}

@media (width <= 640px) {
  .listing-copy-content > div {
    grid-template-columns: 1fr;
    gap: 6px;
  }

  .listing-copy-content .language-line {
    grid-template-columns: 38px minmax(0, 1fr);
  }
}
</style>
