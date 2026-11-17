export interface PlanSkuInputItem {
  sku: string;
  name?: string;
  quantity?: number;
  channel?: "空派" | "卡航" | "海派";
}

const MAX_ITEMS = 500;
const SKU = /^[a-z0-9][a-z0-9._/-]*$/i;
const SKU_LIST_CODE = /^(?=.*\d)[a-z][a-z0-9._/-]*$/i;
const NUMERIC_CELL = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?$/i;
const SHIPPING_CHANNEL = /^(?:空派|卡航|海派)$/;

function splitCells(line: string, delimiter: string): string[] | null {
  const cells: string[] = [];
  let value = "";
  let quoted = false;
  let closed = false;
  for (let index = 0; index < line.length; index++) {
    const character = line[index];
    if (quoted) {
      if (character !== '"') value += character;
      else if (line[index + 1] === '"') {
        value += '"';
        index++;
      } else {
        quoted = false;
        closed = true;
      }
    } else if (character === delimiter) {
      cells.push(value.trim());
      value = "";
      closed = false;
    } else if (character === '"' && !value.trim() && !closed) {
      value = "";
      quoted = true;
    } else if (closed && character.trim()) return null;
    else value += character;
  }
  if (quoted) return null;
  cells.push(value.trim());
  return cells;
}

function headerColumns(cells: string[], shipping: boolean) {
  const labels = cells.map(cell => cell.replace(/\s+/g, "").toLowerCase());
  const sku = labels.findIndex(label =>
    /^(?:本地|商品|产品)?sku(?:编码|编号)?$/.test(label)
  );
  const name = labels.findIndex(label =>
    /^(?:品名|名称|商品名称|产品名称|产品中文名)$/.test(label)
  );
  const quantity = labels.findIndex(label =>
    /^(?:(?:计划)?(?:采购|发货)(?:量|数量|件数)|计划数量|数量|件数|qty|quantity)(?:[（(](?:件|套)[）)])?$/.test(
      label
    )
  );
  const channel = shipping
    ? labels.findIndex(label => /^(?:运输方式|发货方式|物流方式)$/.test(label))
    : -1;
  return sku >= 0 &&
    (name >= 0 || quantity >= 0 || channel >= 0 || cells.length === 1)
    ? { sku, name, quantity, channel }
    : null;
}

/** Parse pasted rows only; product identity and plan quantities still need server validation. */
export function parsePlanSkuInput(
  input: string,
  options: { shipping?: boolean } = {}
): {
  items: PlanSkuInputItem[];
  issues: string[];
} {
  const items = new Map<string, PlanSkuInputItem>();
  const blocked = new Set<string>();
  const issues: string[] = [];
  let columns: ReturnType<typeof headerColumns> = null;
  let firstRow = true;
  const lines = input.replace(/^\uFEFF/, "").split(/\r?\n|\r/);

  const add = (
    sku: string,
    name: string,
    quantityCell: string | undefined,
    line: number,
    channelCell?: string
  ) => {
    if (!SKU.test(sku)) {
      issues.push(`第 ${line} 行：SKU“${sku || "未填写"}”格式不正确。`);
      return;
    }
    const key = sku.toUpperCase();
    if (blocked.has(key)) return;
    let channel: PlanSkuInputItem["channel"];
    if (channelCell?.trim()) {
      if (!SHIPPING_CHANNEL.test(channelCell.trim())) {
        issues.push(
          `第 ${line} 行：${sku} 的运输方式“${channelCell}”须为空派、卡航或海派。`
        );
        items.delete(key);
        blocked.add(key);
        return;
      }
      channel = channelCell.trim() as PlanSkuInputItem["channel"];
    }
    let quantity: number | undefined;
    if (quantityCell?.trim()) {
      quantity = Number(quantityCell);
      if (
        !/^\d+$/.test(quantityCell) ||
        !Number.isSafeInteger(quantity) ||
        quantity < 1 ||
        quantity > 1000000
      ) {
        issues.push(
          `第 ${line} 行：${sku} 的数量“${quantityCell}”须为 1 至 1000000 的整数。`
        );
        items.delete(key);
        blocked.add(key);
        return;
      }
    }
    const previous = items.get(key);
    if (previous?.channel && channel && previous.channel !== channel) {
      issues.push(
        `第 ${line} 行：${sku} 重复运输方式冲突（${previous.channel} 与 ${channel}），请只保留一种方式。`
      );
      items.delete(key);
      blocked.add(key);
      return;
    }
    if (
      previous?.quantity !== undefined &&
      quantity !== undefined &&
      previous.quantity !== quantity
    ) {
      issues.push(
        `第 ${line} 行：${sku} 重复数量冲突（${previous.quantity} 与 ${quantity}），请只保留一个数量。`
      );
      items.delete(key);
      blocked.add(key);
      return;
    }
    items.set(key, {
      sku: previous?.sku ?? sku,
      ...(previous?.name || name ? { name: previous?.name || name } : {}),
      ...(previous?.quantity !== undefined || quantity !== undefined
        ? { quantity: previous?.quantity ?? quantity }
        : {}),
      ...(previous?.channel || channel
        ? { channel: previous?.channel ?? channel }
        : {})
    });
  };

  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    if (!line.trim()) continue;
    const delimiter = line.includes("\t")
      ? "\t"
      : line.includes(",")
        ? ","
        : "";
    const cells = delimiter
      ? splitCells(line, delimiter)
      : line.trim().split(/\s+/);
    if (!cells) {
      issues.push(
        `第 ${index + 1} 行：引号格式不完整，请按 SKU、品名、数量分列。`
      );
      continue;
    }
    if (firstRow) {
      firstRow = false;
      columns = headerColumns(cells, Boolean(options.shipping));
      if (columns) continue;
    }
    if (columns) {
      const trailingChannel = columns.channel === 3 ? 1 : 0;
      const spacedName =
        !delimiter &&
        columns.sku === 0 &&
        columns.name === 1 &&
        columns.quantity === 2 &&
        cells.length > 3 + trailingChannel;
      add(
        cells[columns.sku] || "",
        spacedName
          ? cells.slice(1, -1 - trailingChannel).join(" ")
          : columns.name >= 0
            ? cells[columns.name] || ""
            : "",
        columns.quantity >= 0
          ? cells[
              spacedName ? cells.length - 1 - trailingChannel : columns.quantity
            ] || ""
          : undefined,
        index + 1,
        columns.channel >= 0
          ? spacedName
            ? trailingChannel
              ? cells.at(-1)
              : undefined
            : cells[columns.channel]
          : undefined
      );
    } else if (cells.every(cell => SKU_LIST_CODE.test(cell))) {
      cells.forEach(sku => add(sku, "", undefined, index + 1));
    } else {
      if (options.shipping && delimiter && cells.length >= 4) {
        const values = cells.slice(2).filter(cell => cell !== "");
        if (values.length > 2) {
          issues.push(
            `第 ${index + 1} 行：品名后有多项内容，请保留一个发货量，运输方式可在下拉框选择。`
          );
          continue;
        }
        const channelOnly =
          values.length === 1 && SHIPPING_CHANNEL.test(values[0]);
        add(
          cells[0],
          cells[1],
          channelOnly ? undefined : values[0],
          index + 1,
          channelOnly ? values[0] : values[1]
        );
      } else {
        const [sku, ...rest] = cells;
        let channelCell: string | undefined;
        if (
          options.shipping &&
          rest.length &&
          (SHIPPING_CHANNEL.test(rest.at(-1)!) ||
            (rest.length >= 2 &&
              Boolean(rest.at(-1)?.trim()) &&
              NUMERIC_CELL.test(rest.at(-2)!) &&
              !NUMERIC_CELL.test(rest.at(-1)!)))
        )
          channelCell = rest.pop();
        const last = rest.at(-1);
        const hasQuantity =
          last !== undefined &&
          (NUMERIC_CELL.test(last) || Boolean(delimiter && rest.length >= 2));
        const nameCells = hasQuantity ? rest.slice(0, -1) : rest;
        add(
          sku,
          nameCells.join(delimiter || " "),
          hasQuantity ? last : undefined,
          index + 1,
          channelCell
        );
      }
    }
    if (items.size > MAX_ITEMS) {
      return {
        items: [],
        issues: [...issues, "一次最多输入 500 个 SKU，请分批处理。"]
      };
    }
  }
  return { items: [...items.values()], issues };
}
