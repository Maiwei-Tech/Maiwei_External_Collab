import { defineStore } from "pinia";
import {
  type multiType,
  type positionType,
  store,
  isUrl,
  isEqual,
  isNumber,
  isBoolean,
  getConfig,
  routerArrays,
  storageLocal,
  responsiveStorageNameSpace
} from "../utils";
import { usePermissionStoreHook } from "./permission";
import { isStorageFeesRoute } from "@/router/warehouseStorageFeesAccess";
import { isRetiredPortalRoute } from "@/router/retiredPortalRoutes";

function isHiddenMultiTag(tag?: multiType) {
  return (
    isStorageFeesRoute(tag?.path) ||
    isRetiredPortalRoute(tag?.path) ||
    String(tag?.name ?? "").startsWith("Dashboard_") ||
    tag?.meta?.hiddenTag === true ||
    Boolean(tag?.meta?.externalUrl)
  );
}

function filterVisibleMultiTags(multiTags) {
  return Array.isArray(multiTags)
    ? multiTags.filter(tag => !isHiddenMultiTag(tag))
    : multiTags;
}

function getDefaultMultiTags() {
  return [
    ...routerArrays,
    ...usePermissionStoreHook().flatteningRoutes.filter(v => v?.meta?.fixedTag)
  ] as any;
}

function getConfiguredMultiTagsCache() {
  const configure = storageLocal().getItem<StorageConfigs>(
    `${responsiveStorageNameSpace()}configure`
  );
  const configMultiTagsCache = getConfig()?.MultiTagsCache ?? false;
  if (
    configMultiTagsCache &&
    configure?.multiTagsCacheDefaultApplied !== true
  ) {
    return true;
  }
  return configure?.multiTagsCache ?? configMultiTagsCache;
}

export const useMultiTagsStore = defineStore("pure-multiTags", {
  state: () => {
    const multiTagsCache = getConfiguredMultiTagsCache();
    const cachedTags = filterVisibleMultiTags(
      storageLocal().getItem<StorageConfigs>(
        `${responsiveStorageNameSpace()}tags`
      )
    );
    const defaultTags = getDefaultMultiTags();

    return {
      // 存储标签页信息（路由信息）
      multiTags:
        multiTagsCache && Array.isArray(cachedTags) && cachedTags.length > 0
          ? cachedTags
          : defaultTags,
      multiTagsCache
    };
  },
  getters: {
    getMultiTagsCache(state) {
      return state.multiTagsCache;
    }
  },
  actions: {
    multiTagsCacheChange(multiTagsCache: boolean) {
      this.multiTagsCache = multiTagsCache;
      if (multiTagsCache) {
        storageLocal().setItem(
          `${responsiveStorageNameSpace()}tags`,
          this.multiTags
        );
      } else {
        storageLocal().removeItem(`${responsiveStorageNameSpace()}tags`);
      }
    },
    tagsCache(multiTags) {
      this.getMultiTagsCache &&
        storageLocal().setItem(
          `${responsiveStorageNameSpace()}tags`,
          filterVisibleMultiTags(multiTags)
        );
    },
    handleTags<T>(
      mode: string,
      value?: T | multiType,
      position?: positionType
    ): T {
      switch (mode) {
        case "equal":
          this.multiTags = filterVisibleMultiTags(value);
          this.tagsCache(this.multiTags);
          break;
        case "push":
          {
            const tagVal = value as multiType;
            // hiddenTag / 外部 redirect → 永不进 tag(优先级最高)
            if (isHiddenMultiTag(tagVal)) return;
            // 如果是外链无需添加信息到标签页
            if (isUrl(tagVal?.name)) return;
            // 如果title为空拒绝添加空信息到标签页
            if (tagVal?.meta?.title.length === 0) return;
            // showLink:false 默认不进 tag,但 hiddenTag: false 可显式覆盖
            // ─ 用途:portal tools 表挂载的 internal 工具(brand-generator / email-generator
            //   / prompt-gen)— 这些路由 showLink: false 是为了不在左侧菜单露,
            //   但用户点了之后应该出现 tab。给它们 meta.hiddenTag: false 即可绕过本检查。
            if (
              isBoolean(tagVal?.meta?.showLink) &&
              !tagVal?.meta?.showLink &&
              tagVal?.meta?.hiddenTag !== false
            )
              return;
            const tagPath = tagVal.path;
            const tagHasExits = this.multiTags.some(tag => {
              return (
                tag.path === tagPath &&
                isEqual(tag?.query, tagVal?.query) &&
                isEqual(tag?.params, tagVal?.params)
              );
            });

            if (tagHasExits) return;

            // 动态路由可打开的最大数量
            const dynamicLevel = tagVal?.meta?.dynamicLevel ?? -1;
            if (dynamicLevel > 0) {
              if (
                this.multiTags.filter(e => e?.path === tagPath).length >=
                dynamicLevel
              ) {
                // 如果当前已打开的动态路由数大于dynamicLevel，替换第一个动态路由标签
                const index = this.multiTags.findIndex(
                  item => item?.path === tagPath
                );
                index !== -1 && this.multiTags.splice(index, 1);
              }
            }
            this.multiTags.push(value);
            this.tagsCache(this.multiTags);
            if (
              getConfig()?.MaxTagsLevel &&
              isNumber(getConfig().MaxTagsLevel)
            ) {
              if (this.multiTags.length > getConfig().MaxTagsLevel) {
                this.multiTags.splice(1, 1);
              }
            }
          }
          break;
        case "splice":
          if (!position) {
            const index = this.multiTags.findIndex(v => v.path === value);
            if (index === -1) return;
            this.multiTags.splice(index, 1);
          } else {
            this.multiTags.splice(position?.startIndex, position?.length);
          }
          this.tagsCache(this.multiTags);
          return this.multiTags;
        case "slice":
          return this.multiTags.slice(-1);
      }
    }
  }
});

export function useMultiTagsStoreHook() {
  return useMultiTagsStore(store);
}
