import type {
  PortalApprovalField,
  PortalApprovalSchema
} from "@/api/store-lifecycle";
export type FormValues = Record<string, unknown>;
export type PaymentOwner =
  | { kind: "SHOP"; profile_id: string }
  | { kind: "OTHER"; label: string };

// Keep money as decimal text: no binary floating-point rounding in the total.
function amountCents(value: unknown): bigint | undefined {
  const text = String(value ?? "").trim();
  if (!/^(?:0|[1-9]\d{0,13})(?:\.\d{1,2})?$/.test(text)) return;
  const [whole, fraction = ""] = text.split(".");
  return BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0"));
}
function centsText(cents: bigint) {
  return `${cents / 100n}.${String(cents % 100n).padStart(2, "0")}`;
}
export function formulaTotal(f: PortalApprovalField, values: FormValues) {
  const rows = values[f.source_field || ""];
  if (!Array.isArray(rows) || !rows.length) return "待填写金额";
  let total = 0n;
  for (const row of rows) {
    const cents = amountCents(row[f.amount_field || ""]);
    if (cents === undefined || cents <= 0n) return "请完善各行金额";
    total += cents;
  }
  return `${centsText(total)} ${f.currency || "CNY"}`;
}
export function initialValues(
  fields: PortalApprovalField[],
  schema: PortalApprovalSchema,
  shopId?: string
): FormValues {
  const values: FormValues = {};
  for (const f of fields) {
    if (f.type === "contact") values[f.id] = schema.actor.id;
    if (f.type === "department" && schema.departments.length === 1)
      values[f.id] = schema.departments[0].id;
    if (f.type === "shop" && shopId) values[f.id] = shopId;
    if (f.type === "payment_owner")
      values[f.id] = { kind: "SHOP", profile_id: shopId || "" };
    if (f.type === "fieldList" && f.required)
      values[f.id] = [initialValues(f.children || [], schema, shopId)];
  }
  return values;
}
export function collectValues(
  fields: PortalApprovalField[],
  values: FormValues,
  files: File[],
  prefix = ""
): FormValues {
  const payload: FormValues = {};
  for (const f of fields) {
    if (f.type === "text" || f.type === "formula") continue;
    const value = values[f.id];
    const missing =
      value == null ||
      (typeof value === "string" && !value.trim()) ||
      (Array.isArray(value) && !value.length);
    if (missing) {
      if (f.required) throw Error(`请填写${prefix}${f.name}`);
      continue;
    }
    if (
      f.max_length &&
      typeof value === "string" &&
      value.trim().length > f.max_length
    )
      throw Error(`${prefix}${f.name}最多填写 ${f.max_length} 字。`);
    if (f.type === "fieldList") {
      const target = f.children?.find(field => field.type === "shop");
      if (target) {
        const shops = (value as FormValues[])
          .map(row => row[target.id])
          .filter(Boolean);
        if (new Set(shops).size !== shops.length)
          throw Error(`${f.name}中同一家店只能填写一行。`);
      }
      payload[f.id] = (value as FormValues[]).map((row, i) =>
        collectValues(f.children || [], row, files, `${f.name}第 ${i + 1} 行的`)
      );
    } else if (f.type === "image" || f.type === "attachmentV2") {
      payload[f.id] = (value as File[]).map(file => files.push(file) - 1);
    } else if (f.type === "amount") {
      const cents = amountCents(value);
      if (cents === undefined || cents <= 0n)
        throw Error(
          `${prefix}${f.name}需大于 0，整数最多 14 位，小数最多 2 位。`
        );
      payload[f.id] = centsText(cents);
    } else if (f.type === "payment_owner") {
      const owner = value as PaymentOwner;
      if (owner.kind === "SHOP" && owner.profile_id?.trim())
        payload[f.id] = { kind: "SHOP", profile_id: owner.profile_id.trim() };
      else if (
        owner.kind === "OTHER" &&
        owner.label?.trim() &&
        owner.label.trim().length <= 180
      )
        payload[f.id] = { kind: "OTHER", label: owner.label.trim() };
      else throw Error(`请填写${prefix}${f.name}`);
    } else if (f.type === "number") {
      if (
        !/^\d+$/.test(String(value)) ||
        Number(value) < 1 ||
        Number(value) > 10000
      )
        throw Error(`${prefix}${f.name}需填写 1 至 10000 的整数。`);
      payload[f.id] = String(value);
    } else {
      payload[f.id] = typeof value === "string" ? value.trim() : value;
    }
  }
  return payload;
}
