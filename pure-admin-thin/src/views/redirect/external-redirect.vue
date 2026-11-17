<script setup lang="ts">
import { onMounted } from "vue";
import { useRoute, useRouter } from "vue-router";

defineOptions({ name: "ExternalRedirect" });

const route = useRoute();
const router = useRouter();
const url = (route.meta?.externalUrl as string) || "";

function normalizeLocalPath(rawUrl: string) {
  if (!rawUrl || /^https?:\/\//i.test(rawUrl)) return "";
  return rawUrl.startsWith("/") ? rawUrl : `/${rawUrl}`;
}

function resolveInternalPortalRoute(rawUrl: string) {
  const normalizedPath = normalizeLocalPath(rawUrl);
  if (
    normalizedPath === "/shipping-app" ||
    normalizedPath.startsWith("/shipping-app/")
  ) {
    return "/amz/shipping";
  }
  return "";
}

function resolveExternalUrl(rawUrl: string) {
  if (!rawUrl) return "";
  if (/^https?:\/\//i.test(rawUrl)) return rawUrl;

  const normalizedPath = normalizeLocalPath(rawUrl);

  // 门户后端(18008,经 8850 代理)直出的静态应用:裸域名/https 访问时强制走 :8850,
  // 否则 new URL(path, origin) 会落到 80/443 错端口。新增 app 记得加进这个前缀表。
  const PORTAL_APP_PREFIXES = ["/listing-app/"];
  if (PORTAL_APP_PREFIXES.some(p => normalizedPath.startsWith(p))) {
    const { protocol, hostname, port } = window.location;
    if (!port && hostname === "internal.example.invalid") {
      return `http://${hostname}:8850${normalizedPath}`;
    }
    if (!port && hostname === "localhost") {
      return `http://${hostname}:8850${normalizedPath}`;
    }
    if (
      protocol === "https:" &&
      hostname === "internal.example.invalid" &&
      port === "443"
    ) {
      return `http://${hostname}:8850${normalizedPath}`;
    }
  }

  return new URL(normalizedPath, window.location.origin).toString();
}

const internalPortalRoute = resolveInternalPortalRoute(url);
const resolvedUrl = internalPortalRoute ? "" : resolveExternalUrl(url);

onMounted(() => {
  if (internalPortalRoute) {
    router.replace(internalPortalRoute);
    return;
  }

  if (resolvedUrl) {
    window.open(resolvedUrl, "_blank", "noopener,noreferrer");
  }
  // 回退到上一个页面,若没有历史则去首页
  if (window.history.length > 1) {
    router.back();
  } else {
    router.replace("/welcome");
  }
});
</script>

<template>
  <div class="external-redirect">
    <p>正在打开外部工具…</p>
    <p class="url">{{ resolvedUrl }}</p>
  </div>
</template>

<style scoped>
.external-redirect {
  padding: 48px;
  text-align: center;
  color: var(--el-text-color-secondary);
}
.url {
  font-family: monospace;
  font-size: 12px;
  word-break: break-all;
  margin-top: 8px;
}
</style>
