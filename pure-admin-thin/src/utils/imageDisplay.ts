import { isCosProductImageUrl, mappedPublicImage } from "./publicImageRegistry";

/** Display only: business URLs and Amazon submission payloads keep their original value. */
export function localProductImage(value: string, thumbnail = false): string {
  if (!value) return "";
  const source = mappedPublicImage(value) || value;
  try {
    const url = new URL(source, globalThis.location?.origin);
    const host = url.hostname.toLowerCase();
    const local =
      url.origin === globalThis.location?.origin &&
      /^\/static\/product-images\/[a-f0-9]{2}\/[a-f0-9]{2}\/[a-f0-9]{64}\.(jpg|png|webp|gif)$/.test(
        url.pathname
      ) &&
      !url.search &&
      !url.hash;
    if (
      ["http:", "https:"].includes(url.protocol) &&
      (local || isCosProductImageUrl(source) ||
        ["superbed.cc", "imgdb.cc", "imgdb.cn", "imgdd.cc", "imgos.cn"].some(
          s => host === s || host.endsWith("." + s)
        ))
    ) {
      return (
        "/api/listing/img?u=" +
        encodeURIComponent(source) +
        (thumbnail ? "&size=thumb" : "")
      );
    }
  } catch {
    /* Existing local/blob URLs pass through unchanged. */
  }
  return source;
}
