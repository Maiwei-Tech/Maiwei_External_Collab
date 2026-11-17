/**
 * listing app(同事维护的独立静态前端)URL 解析。
 *
 * 域名改写逻辑移植自 src/views/redirect/external-redirect.vue:11-31
 * (不动原文件防回归;两边逻辑需保持同步):
 * - 生产 https 门户(internal.example.invalid 无端口/443)下,/listing-app/ 静态资源
 *   只在 :8850 后端上,裸相对路径会打到门户域 404 → 改写成 http://host:8850/...
 * - dev(localhost:8848/8850 带端口)同源相对路径走 vite proxy,直接可用。
 */
export function resolveListingAppUrl(rawPath: string): string {
  if (!rawPath) return "";
  if (/^https?:\/\//i.test(rawPath)) return rawPath;

  const normalizedPath = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;

  if (normalizedPath.startsWith("/listing-app/")) {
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
