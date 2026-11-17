import { computed, ref, watch } from "vue";
import { defineStore } from "pinia";
import { store } from "@/store";
import type { OpsProductRow } from "@/api/ops-terminal";
import { useUserStoreHook } from "./user";
import { mergePurchaseCart, purchaseCartKey, type PurchaseCartItem } from "@/views/ops-terminal/purchase-cart";
import { catalogPurchaseKey, type CatalogIdentity, type CatalogPurchaseRow } from "@/api/catalog-purchase";
import { mergeCatalogCart, type CatalogCartItem } from "@/views/ops-terminal/catalog-purchase-cart";

const key = (username: string) => `ops-terminal-purchase-cart:${encodeURIComponent(username)}`;
export const usePurchaseCart = defineStore("pure-purchase-cart", () => {
  const user = useUserStoreHook();
  const items = ref<PurchaseCartItem[]>([]);
  const catalogItems = ref<CatalogCartItem[]>([]);
  const count = computed(() => items.value.length + catalogItems.value.length);
  watch(() => user.username, (username, previous) => {
    try {
      if (previous) sessionStorage.removeItem(key(previous));
      const saved = username ? JSON.parse(sessionStorage.getItem(key(username)) || "[]") : [];
      const result = mergePurchaseCart([], Array.isArray(saved) ? saved : []);
      items.value = result.error ? [] : result.items;
    } catch { items.value = []; }
  }, {immediate:true,flush:"sync"});
  watch(items, rows => {
    if (!user.username) return;
    try {
      if (rows.length) sessionStorage.setItem(key(user.username),JSON.stringify(rows));
      else sessionStorage.removeItem(key(user.username));
    } catch { /* 保留本次内存清单。 */ }
  }, {deep:true,flush:"sync"});
  watch(() => user.username, (username, previous) => {
    try {
      if (previous) sessionStorage.removeItem(`${key(previous)}:catalog`);
      const saved = username ? JSON.parse(sessionStorage.getItem(`${key(username)}:catalog`) || "[]") : [];
      const result = mergeCatalogCart([], Array.isArray(saved) ? saved : [], {}, 100 - items.value.length);
      catalogItems.value = result.error ? [] : result.items;
    } catch { catalogItems.value = []; }
  }, {immediate:true,flush:"sync"});
  watch(catalogItems, rows => {
    if (!user.username) return;
    try {
      if (rows.length) sessionStorage.setItem(`${key(user.username)}:catalog`, JSON.stringify(rows));
      else sessionStorage.removeItem(`${key(user.username)}:catalog`);
    } catch { /* Keep this account's in-memory draft. */ }
  }, {deep:true,flush:"sync"});
  function add(rows: OpsProductRow[], quantities: Record<string, number> = {}) {
    if (!user.username) return "请登录后加入采购清单。";
    const result = mergePurchaseCart(items.value, rows, quantities);
    if (result.error) return result.error;
    if (result.items.length + catalogItems.value.length > 100) return "采购清单最多保留100个商品。";
    items.value = JSON.parse(JSON.stringify(result.items));
    return "";
  }
  function remove(row: OpsProductRow) { items.value = items.value.filter(item => purchaseCartKey(item) !== purchaseCartKey(row)); }
  function contains(row: OpsProductRow) { return items.value.some(item => purchaseCartKey(item) === purchaseCartKey(row)); }
  function clear(operator?: string) { items.value = operator === undefined ? [] : items.value.filter(row => row.operator?.trim() !== operator.trim()); }
  function addCatalog(rows: CatalogPurchaseRow[], quantities: Record<string, number> = {}) {
    if (!user.username) return "请登录后加入采购清单。";
    const result = mergeCatalogCart(catalogItems.value, rows, quantities, 100 - items.value.length);
    if (result.error) return result.error;
    catalogItems.value = JSON.parse(JSON.stringify(result.items));
    return "";
  }
  function removeCatalog(row: CatalogIdentity) { catalogItems.value = catalogItems.value.filter(item => catalogPurchaseKey(item) !== catalogPurchaseKey(row)); }
  function clearCatalog(operator?: string) { catalogItems.value = operator === undefined ? [] : catalogItems.value.filter(row => row.operator?.trim() !== operator.trim()); }
  return {items,catalogItems,count,add,remove,contains,clear,addCatalog,removeCatalog,clearCatalog};
});
export const usePurchaseCartHook = () => usePurchaseCart(store);
