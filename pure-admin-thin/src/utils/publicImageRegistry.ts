const MAX_IMAGES = 1000;
const TTL_MS = 10 * 60 * 1000;
const images = new Map<string, { path: string; expiresAt: number }>();
const BED_HOSTS = ["superbed.cc", "imgdb.cc", "imgdb.cn", "imgdd.cc", "imgos.cn"];

export function isCosProductImageUrl(value: unknown): value is string {
  if (typeof value !== "string") return false;
  try {
    const url = new URL(value);
    const match = /^\/products\/([a-f0-9]{2})\/([a-f0-9]{2})\/([a-f0-9]{64})\.jpg$/.exec(url.pathname);
    return url.origin === "https://internal.example.invalid" && !url.username && !url.password && !url.search && !url.hash
      && !!match && match[1] === match[3].slice(0, 2) && match[2] === match[3].slice(2, 4);
  } catch { return false; }
}

function remoteSource(value: unknown): value is string {
  if (isCosProductImageUrl(value)) return false;
  if (typeof value !== "string" || value.length > 2048 || value !== value.trim()
      || value.includes("\\") || /[\s\u0000-\u001f\u007f]/.test(value)) return false;
  try {
    const url = new URL(value);
    const host = url.hostname;
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password
      && url.port !== "0" && /^[A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9]$/.test(host)
      && host.includes(".") && /[a-z]/i.test(host) && !/\.(localhost|local|internal)$/i.test(host)
      && url.origin !== globalThis.location?.origin
      && !BED_HOSTS.some(host => url.hostname === host || url.hostname.endsWith("." + host))
      && !/(^|\.)(feishu\.cn|larksuite\.com)$/i.test(url.hostname);
  } catch { return false; }
}

export function mappedPublicImage(source: string): string {
  const entry = images.get(source);
  if (!entry) return "";
  if (entry.expiresAt <= Date.now()) {
    images.delete(source);
    return "";
  }
  images.delete(source);
  images.set(source, entry);
  return entry.path;
}

export function needsPublicImageLookup(value: unknown): value is string {
  return remoteSource(value) && !mappedPublicImage(value);
}

export function rememberPublicImage(source: string, path: unknown): void {
  if (!remoteSource(source) || typeof path !== "string") return;
  const match = /^\/static\/product-images\/([a-f0-9]{2})\/([a-f0-9]{2})\/([a-f0-9]{64})\.(jpg|png|webp|gif)$/.exec(path);
  if (!match || match[1] !== match[3].slice(0, 2) || match[2] !== match[3].slice(2, 4)) return;
  images.delete(source);
  images.set(source, { path, expiresAt: Date.now() + TTL_MS });
  while (images.size > MAX_IMAGES) images.delete(images.keys().next().value!);
}

export function clearPublicImageCache(): void {
  images.clear();
}
