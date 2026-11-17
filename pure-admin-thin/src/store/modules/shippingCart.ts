import { computed, ref, watch } from "vue";
import { defineStore } from "pinia";
import { store } from "@/store";
import type { OpsProductRow } from "@/api/ops-terminal";
import { useUserStoreHook } from "./user";
import {
  mergeShippingCart,
  shippingCartKey,
  type ShippingCartChannel,
  type ShippingCartItem
} from "@/views/ops-terminal/shipping-cart";

const storageKey = (username: string) =>
  `ops-terminal-shipping-cart:${encodeURIComponent(username)}`;

function readDraft(username: string): ShippingCartItem[] {
  if (!username) return [];
  try {
    const saved = JSON.parse(
      sessionStorage.getItem(storageKey(username)) ||
      sessionStorage.getItem(`ops-shipping-cart-v1:${username}`) || "[]"
    );
    if (!Array.isArray(saved)) return [];
    const result = mergeShippingCart([], saved);
    return result.error ? [] : result.items;
  } catch {
    // 损坏的草稿或禁用的浏览器存储不影响页面使用。
    return [];
  }
}

function removeDraft(username: string) {
  if (!username) return;
  try {
    sessionStorage.removeItem(storageKey(username));
    sessionStorage.removeItem(`ops-shipping-cart-v1:${username}`);
  } catch {
    // 浏览器策略可能禁止 sessionStorage，内存清单仍会清除。
  }
}

export const useShippingCart = defineStore("pure-shipping-cart", () => {
  const user = useUserStoreHook();
  const items = ref<ShippingCartItem[]>([]);
  const lastOperator = ref("");
  const count = computed(() => items.value.length);

  watch(
    () => user.username,
    (username, previous) => {
      lastOperator.value = "";
      if (previous) removeDraft(previous);
      items.value = readDraft(username);
    },
    { immediate: true, flush: "sync" }
  );
  watch(
    items,
    rows => {
      if (!user.username) return;
      try {
        if (rows.length)
          sessionStorage.setItem(
            storageKey(user.username),
            JSON.stringify(rows)
          );
        else removeDraft(user.username);
      } catch {
        // 存储被禁用或超出配额时，保留本次会话的内存清单。
      }
    },
    { deep: true, immediate: true, flush: "sync" }
  );

  function add(rows: ShippingCartItem[], quantities: Record<string, number> = {}, channels: Record<string, ShippingCartChannel> = {}): string {
    if (!user.username) return "请登录后加入发货清单。";
    const result = mergeShippingCart(items.value, rows, quantities, channels);
    if (result.error) return result.error;
    // 与页面当前行解耦，后续原地更新不能修改已加入的清单。
    items.value = JSON.parse(JSON.stringify(result.items));
    rememberOperator(rows);
    return "";
  }

  function contains(row: OpsProductRow): boolean {
    return items.value.some(
      item => shippingCartKey(item) === shippingCartKey(row)
    );
  }

  function replaceSelection(rows: ShippingCartItem[]): string {
    if (!user.username) return "请登录后加入发货清单。";
    const operators = new Set(rows.map(row => row.operator?.trim()));
    const keys = new Set(rows.map(shippingCartKey));
    const retained = items.value.filter(row => !operators.has(row.operator.trim()) || keys.has(shippingCartKey(row)));
    const result = mergeShippingCart(retained, rows);
    if (result.error) return result.error;
    items.value = JSON.parse(JSON.stringify(result.items));
    rememberOperator(rows);
    return "";
  }

  function rememberOperator(rows: ShippingCartItem[]) {
    const operators = [...new Set(rows.map(row => row.operator.trim()))];
    lastOperator.value = operators.length === 1 ? operators[0] : "";
  }

  function remove(row: OpsProductRow) {
    items.value = items.value.filter(
      item => shippingCartKey(item) !== shippingCartKey(row)
    );
  }

  function clear(operator?: string) {
    items.value =
      operator === undefined
        ? []
        : items.value.filter(item => item.operator.trim() !== operator.trim());
  }

  return { items, count, lastOperator, add, replaceSelection, contains, remove, clear };
});

export function useShippingCartHook() {
  return useShippingCart(store);
}
