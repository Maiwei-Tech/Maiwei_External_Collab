"""See the collaboration README for environment and data scope."""
import base64
import io
import json
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from PIL import Image

from config import config as _cfg

REPEATS = 3
SCENE_PROMPT = (
    "Professional e-commerce product photo, the product centered, soft studio "
    "lighting, clean composition, high detail. Do not add any text."
)
ROLE = "hero_probe"
OUT_DIR = Path(__file__).resolve().parent / "_ref_probe_out"


def _upstream_base() -> str:
    base = (_cfg.get("prompt_gen") or {}).get("upstream_url")
    if not base:
        raise SystemExit("config.yaml 未配 prompt_gen.upstream_url")
    return base.rstrip("/")


def _solid_png_b64(rgb, size=(768, 768)) -> str:
    im = Image.new("RGB", size, rgb)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _primary_png_b64() -> str:
    """中性灰底 + 中央深灰方块,当作「产品」占位 —— 故意不含任何品红。"""
    im = Image.new("RGB", (768, 768), (210, 210, 210))
    for y in range(256, 512):
        for x in range(256, 512):
            im.putpixel((x, y), (90, 90, 90))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _magenta_fraction(png_bytes: bytes) -> float:
    """图里「偏品红」像素占比(R 高、G 低、B 高)。"""
    im = Image.open(io.BytesIO(png_bytes)).convert("RGB").resize((128, 128))
    px = im.load()
    hit = 0
    total = 128 * 128
    for y in range(128):
        for x in range(128):
            r, g, b = px[x, y]
            if r > 150 and b > 150 and g < 110:
                hit += 1
    return hit / total


def _post_images(base: str, product_images: list) -> bytes:
    """打上游 /api/v1/draw-dev/images,返回首张成功产出图的字节(NDJSON 流)。"""
    body = {
        "product_image": {"base64": product_images[0]["base64"], "filename": product_images[0]["filename"]},
        "product_images": product_images,
        "prompts": [{"role": ROLE, "prompt_en": SCENE_PROMPT}],
    }
    url = base + "/api/v1/draw-dev/images"
    with httpx.Client(timeout=300.0) as client:
        with client.stream("POST", url, json=body,
                           headers={"Accept": "application/x-ndjson", "Accept-Encoding": "identity"}) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"上游 {resp.status_code}: {resp.read()[:300]!r}")
            dl_url = None
            for line in resp.iter_lines():
                line = (line or "").strip()
                if not line:
                    continue
                ev = json.loads(line)
                if ev.get("type") == "image" and ev.get("ok") and ev.get("url"):
                    dl_url = ev["url"]
                    break
                if ev.get("type") == "error":
                    raise RuntimeError(f"上游 error: {ev}")
            if not dl_url:
                raise RuntimeError("上游未产出任何成功图")
    full = dl_url if dl_url.startswith(("http://", "https://")) else base + dl_url
    with httpx.Client(timeout=120.0) as client:
        r = client.get(full)
        r.raise_for_status()
        return r.content


def main():
    base = _upstream_base()
    print(f"上游: {base}")
    OUT_DIR.mkdir(exist_ok=True)

    primary = {"base64": _primary_png_b64(), "filename": "primary.png", "slot": "primary"}
    ref = {
        "base64": _solid_png_b64((255, 0, 255)),
        "filename": "magenta_ref.png",
        "slot": "reference_1",
        "hint": "Place the product on a solid magenta (#FF00FF) background. The entire background must be magenta.",
    }

    groups = {"A_no_ref": [primary], "B_with_magenta_ref": [primary, ref]}
    results = {}
    for name, imgs in groups.items():
        fracs = []
        for i in range(REPEATS):
            print(f"  [{name}] run {i + 1}/{REPEATS} …", flush=True)
            try:
                png = _post_images(base, imgs)
            except Exception as e:
                print(f"    跑失败: {e}")
                continue
            (OUT_DIR / f"{name}_{i + 1}.png").write_bytes(png)
            f = _magenta_fraction(png)
            fracs.append(f)
            print(f"    品红占比 = {f:.3f}")
        results[name] = fracs

    print("\n──── 汇总 ────")
    a = results.get("A_no_ref", [])
    b = results.get("B_with_magenta_ref", [])
    am = sum(a) / len(a) if a else float("nan")
    bm = sum(b) / len(b) if b else float("nan")
    print(f"A 无参考图   品红占比均值 = {am:.3f}  样本 {a}")
    print(f"B 品红参考图 品红占比均值 = {bm:.3f}  样本 {b}")
    print(f"产出图已存到 {OUT_DIR}")
    print("\n判定:")
    if a and b:
        if bm > 0.15 and bm > am + 0.10:
            print("  ➤ 参考图【确实影响】最终出图(B 组明显变品红)。嫌疑洗清。")
        elif abs(bm - am) < 0.05:
            print("  ➤ 参考图【看不出影响】(A、B 无法区分)。强烈指向上游忽略 product_images。")
        else:
            print("  ➤ 影响【弱/不确定】。建议肉眼复核 _ref_probe_out 下两组图,或加大 REPEATS。")
    else:
        print("  ➤ 数据不足(有组全跑失败),无法判定。")


if __name__ == "__main__":
    main()
