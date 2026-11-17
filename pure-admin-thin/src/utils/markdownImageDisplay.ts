import { localProductImage } from "./imageDisplay";

/** Rendered HTML only; editor Markdown, upload receipts and links keep their source URLs. */
export function localMarkdownImageHtml(html: string, displayImage: (source: string) => string = localProductImage): string {
  if (typeof DOMParser === "undefined" || !/<img\b/i.test(html)) return html;
  const document = new DOMParser().parseFromString(html, "text/html");
  let changed = false;
  for (const image of Array.from(document.querySelectorAll("img[src]"))) {
    const source = image.getAttribute("src") || "";
    const display = displayImage(source);
    if (display !== source) {
      if (display) image.setAttribute("src", display);
      else image.removeAttribute("src");
      changed = true;
    }
  }
  return changed ? document.body.innerHTML : html;
}
