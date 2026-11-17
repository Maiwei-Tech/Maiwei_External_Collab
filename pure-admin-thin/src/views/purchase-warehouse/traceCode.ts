import "../../../../backend/purchase_warehouse/public/lib/waybill-input.js";

export type TraceLabelKind = "text" | "package" | "unit" | "kid" | "board";
export interface TraceLabelInput {
  kind: TraceLabelKind;
  value: string;
  display: string;
}

/** 只提取身份，不跟随二维码地址；完整 URL、token 永不发给查询接口。 */
export function parseTraceCode(raw: string): TraceLabelInput {
  const s = (raw || "").trim();
  if (!s || s.length > 4096 || /[\r\n\u0000]/.test(s))
    throw new Error("标签内容不正确，请核对单号");
  if (s.startsWith("MMM=")) {
    const number = (globalThis as typeof globalThis & {
      MWWaybill: { parse: (raw: string) => { number: string } };
    }).MWWaybill.parse(s).number;
    return { kind: "text", value: number, display: number };
  }
  const prefixed = s.match(
    /^(单元|unit|子件|kid|板号|board)(?:\s*[:：#]\s*|\s+)(.+)$/i
  );
  if (prefixed) {
    const name = prefixed[1].toLowerCase();
    const kind = ["单元", "unit"].includes(name)
      ? "unit"
      : ["子件", "kid"].includes(name)
        ? "kid"
        : "board";
    return label(kind, prefixed[2]);
  }
  if (/^[a-z][a-z\d+.-]*:/i.test(s) && !/^https?:\/\//i.test(s))
    throw new Error("这不是仓库查询标签，请输入单号");
  if (/^https?:\/\//i.test(s) || /^[/?#]/.test(s)) {
    let url: URL;
    try {
      url = new URL(s, "https://warehouse.invalid");
    } catch {
      throw new Error("二维码地址无法识别，请输入单号");
    }
    const hash = url.hash.slice(1);
    const hashQuery = hash.includes("?")
      ? hash.slice(hash.indexOf("?") + 1)
      : "";
    const query = new URLSearchParams(url.search);
    const fragment = new URLSearchParams(hashQuery);
    const candidates: TraceLabelInput[] = [];
    for (const [key, kind] of [
      ["kid", "kid"],
      ["unit_id", "unit"],
      ["unit", "unit"],
      ["board", "board"]
    ] as const) {
      for (const value of [...query.getAll(key), ...fragment.getAll(key)]) {
        candidates.push(label(kind, value));
      }
    }
    if (candidates.length !== 1)
      throw new Error("二维码未明确指向一件货或一块板，请输入单号");
    return candidates[0];
  }
  if (s.length > 200 || /[?#{}\[\]"']/.test(s))
    throw new Error("请使用单号，或扫描有效的仓库标签");
  return { kind: "text", value: s, display: s };
}

export function chooseTraceCandidate(candidates: { raw: string }[]): string | null {
  const values = new Map<string, { raw: string; child: boolean }>();
  for (const { raw } of candidates) {
    try {
      const code = parseTraceCode(raw);
      const key = `${code.kind}:${code.value}`;
      const child = raw.trim().startsWith("MMM=");
      if (!values.has(key) || child) values.set(key, { raw, child });
    } catch {
      if (raw.trim().startsWith("MMM=")) throw new Error("面单二维码无法识别，请重扫运单条码或输入单号。");
    }
  }
  const codes = [...values.values()];
  const children = codes.filter(code => code.child);
  const selected = children.length ? children : codes;
  if (selected.length > 1) throw new Error("识别到多个号码，请对准当前这箱的运单条码重扫。");
  return selected[0]?.raw || null;
}

function label(kind: "unit" | "kid" | "board", value: string): TraceLabelInput {
  value = value.trim();
  if ((kind === "unit" || kind === "kid") && !/^[1-9]\d{0,17}$/.test(value))
    throw new Error("标签编号不正确，请核对单元号或子件号");
  if (
    kind === "board" &&
    (!value.trim() || value.length > 64 || /[?#\r\n]/.test(value))
  )
    throw new Error("板号不正确，请核对标签");
  const title = { unit: "单元", kid: "子件", board: "板号" }[kind];
  return { kind, value, display: `${title} ${value}` };
}
