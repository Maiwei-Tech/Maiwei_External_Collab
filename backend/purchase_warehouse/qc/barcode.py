"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import List

__all__ = [
    "encode_code128b", "encode_code128c",
    "code128_modules", "code128b_modules", "code128_svg", "QUIET_MODULES",
]




_PATTERNS: List[str] = [
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312",
    "132212", "221213", "221312", "231212", "112232", "122132", "122231", "113222",
    "123122", "123221", "223211", "221132", "221231", "213212", "223112", "312131",
    "311222", "321122", "321221", "312212", "322112", "322211", "212123", "212321",
    "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121",
    "313121", "211331", "231131", "213113", "213311", "213131", "311123", "311321",
    "331121", "312113", "312311", "332111", "314111", "221411", "431111", "111224",
    "111422", "121124", "121421", "141122", "141221", "112214", "112412", "122114",
    "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112",
    "421211", "212141", "214121", "412121", "111143", "111341", "131141", "114113",
    "114311", "411113", "411311", "113141", "114131", "311141", "411131", "211412",
    "211214", "211232", "2331112",
]

_START_B = 104
_START_C = 105
_STOP = 106



QUIET_MODULES = 10


def encode_code128c(digits: str) -> List[int]:
    """See the collaboration README for environment and data scope."""
    s = (digits or "").strip()
    if not s or not s.isdigit():
        raise ValueError("Code128-C 只能编码纯数字")
    if len(s) % 2:
        s = "0" + s

    values = [_START_C]
    values += [int(s[i:i + 2]) for i in range(0, len(s), 2)]

    
    checksum = values[0]
    for pos, v in enumerate(values[1:], start=1):
        checksum += pos * v
    values.append(checksum % 103)

    values.append(_STOP)
    return values


def encode_code128b(text: str) -> List[int]:
    """See the collaboration README for environment and data scope."""
    s = str(text or "")
    if not s:
        raise ValueError("Code128-B 不能编码空串")
    bad = [ch for ch in s if not 32 <= ord(ch) <= 126]
    if bad:
        raise ValueError(f"Code128-B 只能编码 ASCII 32-126,遇到 {bad[0]!r}")

    values = [_START_B]
    values += [ord(ch) - 32 for ch in s]

    
    checksum = values[0]
    for pos, v in enumerate(values[1:], start=1):
        checksum += pos * v
    values.append(checksum % 103)

    values.append(_STOP)
    return values


def _modules(values: List[int]) -> List[int]:
    """符号值序列 → 模块宽度序列(交替 条、空、条、空…,以条开头、以条结尾)。"""
    out: List[int] = []
    for v in values:
        out.extend(int(ch) for ch in _PATTERNS[v])
    return out


def code128_modules(digits: str) -> List[int]:
    """模块宽度序列 —— **两个渲染器共用的唯一真源**。

    网页打印走 `code128_svg`(SVG),PDF 走 `qc/pdf.py`(直接画矩形)。
    两边**都从这里取模块序列**,不许各自再编一遍 —— 条码是实扫验证过的东西,
    两份编码实现迟早会漂,而漂了之后纸上看不出来、只有扫码枪知道。
    """
    return _modules(encode_code128c(digits))


def code128b_modules(text: str) -> List[int]:
    """B 子集的模块宽度序列 —— **与 `code128_modules` 平行,不是它的替代**。

    只有周转板标签(`qc/board_labels_pdf.py`)用它。面单那条纯数字的路继续走 C:
    C 更密,而且那条路是实扫验证过的,改道等于把验证作废。
    """
    return _modules(encode_code128b(text))


def code128_svg(
    digits: str,
    *,
    module_px: float = 2.0,
    height_px: float = 60.0,
    show_text: bool = True,
) -> str:
    """生成 Code 128-C 的 SVG 字符串。前端直接 innerHTML 塞进去即可。

    `module_px` 是最窄条的宽度。**印小了扫不出** —— 热敏标签机建议 ≥2px@203dpi,
    实扫不过先把这个值调大再怀疑别的。
    """
    mods = code128_modules(digits)

    total_modules = sum(mods) + QUIET_MODULES * 2
    width = total_modules * module_px
    text_h = 14.0 if show_text else 0.0
    total_h = height_px + text_h

    rects: List[str] = []
    x = QUIET_MODULES * module_px
    is_bar = True                      
    for w in mods:
        if is_bar:
            rects.append(
                f'<rect x="{x:.2f}" y="0" width="{w * module_px:.2f}" '
                f'height="{height_px:.2f}" fill="#000"/>'
            )
        x += w * module_px
        is_bar = not is_bar

    label = ""
    if show_text:
        label = (
            f'<text x="{width / 2:.2f}" y="{total_h - 2:.2f}" text-anchor="middle" '
            f'font-family="monospace" font-size="12" fill="#000">{digits}</text>'
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.2f}" '
        f'height="{total_h:.2f}" viewBox="0 0 {width:.2f} {total_h:.2f}">'
        f'<rect width="{width:.2f}" height="{total_h:.2f}" fill="#fff"/>'
        f"{''.join(rects)}{label}</svg>"
    )
