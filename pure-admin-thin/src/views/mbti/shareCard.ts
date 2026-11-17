// 结果长图渲染器 —— 纯 Canvas 手写,**不引入任何依赖**。
//
// 为什么不用 html2canvas / dom-to-image 这类库:
//   1. 项目内网禁 CDN、也不鼓励为 UI 加包(STYLE.md §7)
//   2. 截 DOM 会把导航、按钮、滚动条一起截进去,还得写一堆「导出时隐藏这个」的样式
//   3. 分享卡的排版本来就该和网页不同(窄、竖、信息更密),手绘反而更好控
//
// 两趟渲染:第一趟在一张 1px 高的探针画布上跑同一段绘制代码,只为了把总高度量出来
// (measureText 照常可用、绘制被裁掉);第二趟才按真实高度画。同一份代码跑两次,
// 不会出现「量的和画的不一样」。
import type { MbtiDim, MbtiLetter, MbtiResult } from "@/api/mbti";
import {
  DIMENSIONS,
  POLES,
  functionStack,
  letterNames,
  typeMeta
} from "./interpretation";

// ---------- 画布常量(CSS 像素;导出时按 SCALE 倍投影)----------
const W = 720;
const PAD = 52;
const CONTENT = W - PAD * 2;
const SCALE = 2; // 2 倍图,微信/飞书里放大不糊

const INK = "#18181b";
const INK_BODY = "#3f3f46";
const INK_MUTED = "#71717a";
const INK_FAINT = "#a1a1aa";
const LINE = "#e5e7eb";
const BRAND = "#024eba";
const TEAL = "#14a89b";
const BG = "#ffffff";

const SANS = '"PingFang SC", "Microsoft YaHei", "Hiragino Sans GB", sans-serif';
const MONO = '"JetBrains Mono", "Cascadia Mono", Consolas, monospace';

function font(weight: number, size: number, mono = false): string {
  return `${weight} ${size}px ${mono ? MONO : SANS}`;
}

/**
 * 中英混排折行。中文没有空格,不能按词断 —— 逐字累加宽度;遇到英文单词则整词处理,
 * 避免把 "Introverted" 拦腰截断。
 */
function wrapText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number
): string[] {
  const lines: string[] = [];
  let line = "";
  // 把连续的 ASCII 词(字母/数字/常见符号)聚成一个不可分割的 token
  const tokens = text.match(/[A-Za-z0-9@._%+-]+|[\s\S]/g) || [];
  for (const tk of tokens) {
    if (tk === "\n") {
      lines.push(line);
      line = "";
      continue;
    }
    const candidate = line + tk;
    if (ctx.measureText(candidate).width > maxWidth && line) {
      lines.push(line);
      // 行首不留标点
      line = /^[,，。、;;:：!！?？)）】」』%]/.test(tk) ? line + tk : tk;
      if (line !== tk) {
        lines[lines.length - 1] = line;
        line = "";
      }
    } else {
      line = candidate;
    }
  }
  if (line) lines.push(line);
  return lines;
}

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function fmtDate(iso: string | null): string {
  const d = iso ? new Date(iso) : new Date();
  if (isNaN(d.getTime())) return "";
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** 画一段正文,返回新的 y。 */
function paragraph(
  ctx: CanvasRenderingContext2D,
  text: string,
  y: number,
  opts: {
    size?: number;
    weight?: number;
    color?: string;
    lineHeight?: number;
    x?: number;
    maxWidth?: number;
  } = {}
): number {
  const size = opts.size ?? 15;
  const lh = opts.lineHeight ?? size * 1.85;
  const x = opts.x ?? PAD;
  const max = opts.maxWidth ?? CONTENT;
  ctx.font = font(opts.weight ?? 400, size);
  ctx.fillStyle = opts.color ?? INK_BODY;
  ctx.textAlign = "left";
  for (const line of wrapText(ctx, text, max)) {
    ctx.fillText(line, x, y + size);
    y += lh;
  }
  return y;
}

function sectionTitle(
  ctx: CanvasRenderingContext2D,
  label: string,
  y: number
): number {
  ctx.font = font(600, 12, true);
  ctx.fillStyle = BRAND;
  ctx.textAlign = "left";
  ctx.fillText(label.toUpperCase(), PAD, y + 12);
  return y + 28;
}

function divider(ctx: CanvasRenderingContext2D, y: number): number {
  ctx.strokeStyle = LINE;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(PAD, y + 0.5);
  ctx.lineTo(W - PAD, y + 0.5);
  ctx.stroke();
  return y + 1;
}

/** 一整趟绘制;返回内容总高度。两趟共用,保证量出来的和画出来的一致。 */
function paint(ctx: CanvasRenderingContext2D, result: MbtiResult): number {
  const meta = typeMeta(result.type_code);
  const stack = functionStack(result.type_code);

  // 背景
  ctx.fillStyle = BG;
  ctx.fillRect(0, 0, W, 100000);

  // 顶部品牌条
  const grad = ctx.createLinearGradient(0, 0, W, 0);
  grad.addColorStop(0, BRAND);
  grad.addColorStop(1, TEAL);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, 6);

  let y = 52;

  // ---------- 头部 ----------
  ctx.textAlign = "center";
  ctx.font = font(500, 12, true);
  ctx.fillStyle = BRAND;
  ctx.fillText("MBTI 十六型性格测评", W / 2, y + 12);
  y += 34;

  ctx.font = font(700, 84, true);
  ctx.fillStyle = BRAND;
  ctx.fillText(result.type_code || "—", W / 2, y + 66);
  y += 92;

  if (meta) {
    ctx.font = font(600, 19);
    ctx.fillStyle = INK;
    ctx.fillText(`${meta.nickname} · ${meta.tagline}`, W / 2, y + 19);
    y += 30;
  }

  ctx.font = font(400, 14);
  ctx.fillStyle = INK_MUTED;
  ctx.fillText(letterNames(result.type_code), W / 2, y + 14);
  y += 34;
  ctx.textAlign = "left";

  y = divider(ctx, y) + 30;

  // ---------- 四个偏好 ----------
  y = sectionTitle(ctx, "Dimensions · 四个偏好", y);

  for (const d of DIMENSIONS) {
    const low = d.low as MbtiLetter;
    const high = d.high as MbtiLetter;
    const picked = result.letters[d.dim as MbtiDim];
    const highPct = result.percentages[high] ?? 50;

    // 两端字母 + 名称
    ctx.font = font(700, 17, true);
    ctx.fillStyle = picked === low ? BRAND : INK_FAINT;
    ctx.textAlign = "left";
    ctx.fillText(low, PAD, y + 16);
    ctx.font = font(400, 13);
    ctx.fillText(POLES[low].name, PAD + 20, y + 16);

    ctx.font = font(700, 17, true);
    ctx.fillStyle = picked === high ? TEAL : INK_FAINT;
    ctx.textAlign = "right";
    ctx.fillText(high, W - PAD, y + 16);
    ctx.font = font(400, 13);
    ctx.fillText(POLES[high].name, W - PAD - 20, y + 16);

    // 轴标题居中
    ctx.textAlign = "center";
    ctx.font = font(400, 13);
    ctx.fillStyle = INK_FAINT;
    ctx.fillText(d.title, W / 2, y + 16);
    ctx.textAlign = "left";
    y += 28;

    // 轨道
    const trackY = y + 5;
    ctx.fillStyle = "#eef1f5";
    roundRect(ctx, PAD, trackY, CONTENT, 10, 5);
    ctx.fill();
    // 中线
    ctx.strokeStyle = "#cbd5e1";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(W / 2 + 0.5, trackY - 4);
    ctx.lineTo(W / 2 + 0.5, trackY + 14);
    ctx.stroke();
    // 指针
    const pinX = PAD + (CONTENT * highPct) / 100;
    ctx.beginPath();
    ctx.arc(pinX, trackY + 5, 9, 0, Math.PI * 2);
    ctx.fillStyle = "#fff";
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = picked === high ? TEAL : BRAND;
    ctx.stroke();
    y += 26;

    // 百分比 + 临界提示
    ctx.font = font(400, 12.5, true);
    ctx.fillStyle = INK_FAINT;
    ctx.textAlign = "left";
    ctx.fillText(`${result.percentages[low]}%`, PAD, y + 12);
    ctx.textAlign = "right";
    ctx.fillText(`${result.percentages[high]}%`, W - PAD, y + 12);
    if (result.borderline?.[d.dim as MbtiDim]) {
      ctx.textAlign = "center";
      ctx.font = font(400, 12.5);
      ctx.fillStyle = "#b45309";
      ctx.fillText("接近临界 · 重测可能变", W / 2, y + 12);
    }
    ctx.textAlign = "left";
    y += 30;
  }

  y = divider(ctx, y) + 30;

  // ---------- 型号解读 ----------
  if (meta) {
    y = sectionTitle(ctx, `Profile · ${meta.code} 解读`, y);
    y = paragraph(ctx, meta.summary, y, { size: 15, color: INK_BODY });
    y += 14;

    const colW = (CONTENT - 24) / 2;
    const colStartY = y;
    let leftY = colStartY;
    let rightY = colStartY;

    ctx.font = font(600, 13.5);
    ctx.fillStyle = BRAND;
    ctx.fillText("可能的优势", PAD, leftY + 13);
    ctx.fillText("值得留意", PAD + colW + 24, rightY + 13);
    leftY += 24;
    rightY += 24;

    for (const s of meta.strengths) {
      leftY = paragraph(ctx, `· ${s}`, leftY, {
        size: 13.5,
        color: INK_MUTED,
        x: PAD,
        maxWidth: colW,
        lineHeight: 23
      });
    }
    for (const wch of meta.watchouts) {
      rightY = paragraph(ctx, `· ${wch}`, rightY, {
        size: 13.5,
        color: INK_MUTED,
        x: PAD + colW + 24,
        maxWidth: colW,
        lineHeight: 23
      });
    }
    y = Math.max(leftY, rightY) + 16;

    // 协作提示
    const tipLines = wrapText(ctx, meta.collaboration, CONTENT - 32);
    ctx.font = font(400, 13.5);
    const boxH = tipLines.length * 24 + 26;
    ctx.fillStyle = "#f3f6fc";
    roundRect(ctx, PAD, y, CONTENT, boxH, 10);
    ctx.fill();
    let ty = y + 13;
    ctx.fillStyle = INK_BODY;
    ctx.font = font(600, 13.5);
    ctx.fillText("协作提示", PAD + 16, ty + 13);
    ty += 24;
    ctx.font = font(400, 13.5);
    for (const l of tipLines) {
      ctx.fillText(l, PAD + 16, ty + 13);
      ty += 24;
    }
    y += boxH + 30;
    y = divider(ctx, y) + 30;
  }

  // ---------- 八维认知功能 ----------
  if (stack) {
    y = sectionTitle(ctx, "Functions · 八维认知功能", y);
    const alpha = [1, 0.62, 0.36, 0.18];
    stack.forEach((s, i) => {
      const rowTop = y;
      // 左侧层级色条
      ctx.globalAlpha = alpha[i];
      ctx.fillStyle = BRAND;
      ctx.fillRect(PAD, rowTop, 3, 46);
      ctx.globalAlpha = 1;

      ctx.font = font(700, 17, true);
      ctx.fillStyle = BRAND;
      ctx.fillText(s.fn.code, PAD + 16, rowTop + 16);

      ctx.font = font(600, 14);
      ctx.fillStyle = INK;
      ctx.fillText(`${s.roleLabel} · ${s.fn.name}`, PAD + 60, rowTop + 16);

      let by = rowTop + 24;
      by = paragraph(ctx, s.fn.blurb, by, {
        size: 13,
        color: INK_MUTED,
        x: PAD + 60,
        maxWidth: CONTENT - 60,
        lineHeight: 21
      });
      y = Math.max(rowTop + 46, by) + 12;
    });
    y = divider(ctx, y) + 26;
  }

  // ---------- 页脚 ----------
  ctx.textAlign = "left";
  ctx.font = font(400, 13, true);
  ctx.fillStyle = INK_FAINT;
  ctx.fillText(
    `${result.candidate_name} · ${fmtDate(result.submitted_at)}`,
    PAD,
    y + 13
  );
  y += 26;

  y = paragraph(
    ctx,
    "结果仅供自我认知与团队沟通参考,不作为招聘、晋升、绩效等人事决策依据;性格偏好会随情境和时间变化,换个时间重测结果可能不同。",
    y,
    { size: 12.5, color: INK_FAINT, lineHeight: 21 }
  );

  return y + 40;
}

/** 渲染成 PNG Blob。 */
export async function renderShareCard(result: MbtiResult): Promise<Blob> {
  // 第一趟:探针画布,只为量高度(绘制被裁掉,measureText 照常可用)
  const probe = document.createElement("canvas");
  probe.width = W;
  probe.height = 1;
  const pctx = probe.getContext("2d");
  if (!pctx) throw new Error("当前浏览器不支持 Canvas,无法导出长图");
  const height = Math.ceil(paint(pctx, result));

  // 第二趟:真实画布
  const canvas = document.createElement("canvas");
  canvas.width = W * SCALE;
  canvas.height = height * SCALE;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("当前浏览器不支持 Canvas,无法导出长图");
  ctx.scale(SCALE, SCALE);
  ctx.textBaseline = "alphabetic";
  paint(ctx, result);

  return new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(blob => {
      if (blob) resolve(blob);
      else reject(new Error("生成图片失败"));
    }, "image/png");
  });
}

export function shareCardFilename(result: MbtiResult): string {
  const date = fmtDate(result.submitted_at).replace(/-/g, "");
  const name = (result.candidate_name || "").replace(/[\\/:*?"<>|\s]/g, "");
  return `MBTI-${result.type_code || "result"}-${name}-${date}.png`;
}
