import type { LocationQuery, LocationQueryRaw } from "vue-router";

export const listPath = "/fba-automation/index";
const text = (value: LocationQuery[string]) =>
  typeof value === "string" ? value.trim() : "";
const date = (value: LocationQuery[string]) => {
  const raw = text(value);
  const parsed = new Date(raw);
  return /^\d{4}-\d{2}-\d{2}$/.test(raw) &&
    !Number.isNaN(parsed.getTime()) &&
    parsed.toISOString().slice(0, 10) === raw
    ? raw
    : "";
};

export function readListQuery(query: LocationQuery) {
  const page = Number(text(query.page));
  const pageSize = Number(text(query.pageSize));
  const start = date(query.start);
  const end = date(query.end);
  return {
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
    pageSize: [10, 20, 50].includes(pageSize) ? pageSize : 10,
    serial: text(query.serial),
    shop: text(query.shop),
    status: text(query.status),
    start: start && end && start <= end ? start : "",
    end: start && end && start <= end ? end : ""
  };
}

export function listQuery(
  state: ReturnType<typeof readListQuery>
): LocationQueryRaw {
  return {
    page: String(state.page),
    pageSize: String(state.pageSize),
    serial: state.serial.trim() || undefined,
    shop: state.shop.trim() || undefined,
    status: state.status || undefined,
    start: state.start || undefined,
    end: state.end || undefined
  };
}

/** 只返回固定列表页和已知筛选参数，不接受任意跳转地址。 */
export const listLocation = (query: LocationQuery) => ({
  path: listPath,
  query: listQuery(readListQuery(query))
});
