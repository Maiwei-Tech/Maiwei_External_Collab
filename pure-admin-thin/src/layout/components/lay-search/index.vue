<script setup lang="ts">
import { useBoolean } from "../../hooks/useBoolean";
import SearchModal from "./components/SearchModal.vue";

const { bool: show, toggle } = useBoolean();
function handleSearch() {
  toggle();
}
</script>

<template>
  <div>
    <button
      type="button"
      aria-label="搜索菜单"
      aria-haspopup="dialog"
      :aria-expanded="show"
      class="search-container w-[40px] h-[48px] flex-c cursor-pointer border-0 bg-transparent navbar-bg-hover"
      @click="handleSearch"
    >
      <IconifyIconOffline icon="ri/search-line" />
    </button>
    <SearchModal v-model:value="show" />
  </div>
</template>
