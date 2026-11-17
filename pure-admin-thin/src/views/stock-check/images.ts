/** Product metadata URLs only; reject executable schemes and URL user information. */
export function safeProductImageUrl(value: unknown): string {
  if (
    typeof value !== "string" ||
    value.includes("\\") ||
    /[\u0000-\u001f\u007f]/.test(value)
  )
    return "";
  const source = value.trim();
  const authority = /^https?:\/\/([^/?#]+)/i.exec(source);
  if (!authority || authority[1].includes("@") || /\s/.test(authority[1]))
    return "";
  try {
    const url = new URL(source);
    return (url.protocol === "https:" || url.protocol === "http:") &&
      !!url.hostname &&
      !url.username &&
      !url.password
      ? source
      : "";
  } catch {
    return "";
  }
}
