import type { DimensionCount } from "./units";

export interface Point {
  x: number;
  y: number;
}

export const PREVIEW_CANVAS = {
  width: 320,
  height: 200,
  padding: 30
} as const;

export interface RectangleGeometry {
  kind: "rectangle";
  scale: number;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface CuboidGeometry {
  kind: "cuboid";
  scale: number;
  front: Point[];
  top: Point[];
  side: Point[];
  depthVector: Point;
  edgeLengths: {
    length: number;
    width: number;
    height: number;
  };
}

export type DimensionPreviewGeometry = RectangleGeometry | CuboidGeometry;

/**
 * 将长、宽、高按同一个 scale 放入固定画布。
 * 三维只做 45° 斜投影，不给较短的厚度设置视觉下限。
 */
export function calculateDimensionPreview(
  values: readonly number[],
  dimensionCount: DimensionCount
): DimensionPreviewGeometry | null {
  const active = values.slice(0, dimensionCount);
  if (
    active.length !== dimensionCount ||
    active.some(value => !Number.isFinite(value) || value <= 0)
  ) {
    return null;
  }

  const length = active[0]!;
  const width = active[1]!;
  const height = active[2] ?? 0;
  const { width: canvasWidth, height: canvasHeight, padding } = PREVIEW_CANVAS;
  const availableWidth = canvasWidth - padding * 2;
  const availableHeight = canvasHeight - padding * 2;

  if (dimensionCount === 2) {
    const scale = Math.min(availableWidth / length, availableHeight / width);
    const shapeWidth = length * scale;
    const shapeHeight = width * scale;
    return {
      kind: "rectangle",
      scale,
      x: (canvasWidth - shapeWidth) / 2,
      y: (canvasHeight - shapeHeight) / 2,
      width: shapeWidth,
      height: shapeHeight
    };
  }

  const diagonal = Math.SQRT1_2;
  const scale = Math.min(
    availableWidth / (length + height * diagonal),
    availableHeight / (width + height * diagonal)
  );
  const lengthPx = length * scale;
  const widthPx = width * scale;
  const heightPx = height * scale;
  const depth = heightPx * diagonal;
  const boxWidth = lengthPx + depth;
  const boxHeight = widthPx + depth;
  const x = (canvasWidth - boxWidth) / 2;
  const y = (canvasHeight - boxHeight) / 2;

  const frontTopLeft = { x, y: y + depth };
  const frontTopRight = { x: x + lengthPx, y: y + depth };
  const frontBottomRight = {
    x: x + lengthPx,
    y: y + depth + widthPx
  };
  const frontBottomLeft = { x, y: y + depth + widthPx };
  const backTopLeft = { x: x + depth, y };
  const backTopRight = { x: x + depth + lengthPx, y };
  const backBottomRight = {
    x: x + depth + lengthPx,
    y: y + widthPx
  };

  return {
    kind: "cuboid",
    scale,
    front: [frontTopLeft, frontTopRight, frontBottomRight, frontBottomLeft],
    top: [frontTopLeft, backTopLeft, backTopRight, frontTopRight],
    side: [frontTopRight, backTopRight, backBottomRight, frontBottomRight],
    depthVector: { x: depth, y: -depth },
    edgeLengths: {
      length: lengthPx,
      width: widthPx,
      height: heightPx
    }
  };
}
