"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple





_UNSUPPORTED = (
    "<tableParts",
    "<customSheetViews",
    "<oleObjects",
    "<controls",
    "<scenarios",
    "<dataConsolidate",
)

_CELL_RE = re.compile(r'(<c\s[^>]*\br=")([A-Z]{1,3})(\d+)(")')
_ROW_SPANS_RE = re.compile(r'(<row\b[^>]*\bspans=")(\d+):(\d+)(")')
_COL_RE = re.compile(r"<col\b[^>]*/>")
_REF_ATTR_RE = re.compile(r'\b(ref|sqref|topLeftCell|activeCell)="([^"]*)"')
_XM_SQREF_RE = re.compile(r"(<xm:sqref>)([^<]*)(</xm:sqref>)")



_F_RE = re.compile(r"<f\b[^>]*?(?:/>|>(?P<body>.*?)</f>)", re.DOTALL)

_TOKEN_RE = re.compile(r"(\$?)([A-Za-z]{1,3})(\$?)(\d+)|[A-Za-z_一-鿿][A-Za-z0-9_.一-鿿]*")


_POSSIBLE_COLUMN_RE = re.compile(r"([A-Za-z]{1,3})(?=\$?\d|:)|(?<=:)\$?([A-Za-z]{1,3})")
_ENTITIES = (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'"), ("&amp;", "&"))



_NUMERIC_ENTITY_RE = re.compile(r"&#(x[0-9A-Fa-f]+|\d+);")


class SurgeryError(RuntimeError):
    """结构不支持 / 自校验没过。调用方必须当作「这个文件不能写」,不能降级继续。"""




def col_to_num(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def num_to_col(num: int) -> str:
    out = ""
    while num:
        num, rem = divmod(num - 1, 26)
        out = chr(65 + rem) + out
    return out





MAX_COL = 16384


def _shift_col_letters(letters: str, at: int) -> str:
    num = col_to_num(letters)
    if num < at or num >= MAX_COL:
        return letters
    return num_to_col(num + 1)


def _shift_ref(ref: str, at: int) -> str:
    """单个引用:`AD3` / `$AD$3` / `AD`(整列) / `3`(整行)。"""
    m = re.fullmatch(r"(\$?)([A-Z]{1,3})?(\$?)(\d*)", ref)
    if not m or (not m.group(2) and not m.group(4)):
        return ref
    d1, letters, d2, digits = m.groups()
    if letters:
        letters = _shift_col_letters(letters, at)
    return f"{d1}{letters or ''}{d2}{digits}"


def _shift_array_formula(af, at: int):
    """数组公式 → `("ref", "公式")` 元组,顺便按 `at` 位移。

    `ArrayFormula` 没有 `__eq__`,逐格比对时直接比对象就是比身份,内容相同也判不等 ——
    一张表里只要有一个 CSE 公式,`verify_insert` 就会整片误报(DEMO-B26C-DE 的 `日单量!O7:O10`
    就是这么炸的)。摊成可比较的元组之后,ref 和公式各自按同一套规则位移。
    `at = 0` 表示不位移(用来规范化新件那一侧)。
    """
    ref = _shift_range(af.ref, at) if at else af.ref
    text = _shift_formula(af.text, at) if at else af.text
    return ("array", ref, text)


def _shift_range(rng: str, at: int) -> str:
    return ":".join(_shift_ref(part, at) for part in rng.split(":"))


def _shift_sqref(sqref: str, at: int) -> str:
    return " ".join(_shift_range(part, at) for part in sqref.split() if part)


def _walk_formula(formula: str, transform, *, only_sheet: Optional[str] = None) -> str:
    """See the collaboration README for environment and data scope."""
    out: List[str] = []
    i, n = 0, len(formula)
    cross_sheet = False
    
    sheet_is_target = False
    last_name = ""
    while i < n:
        ch = formula[i]
        if ch == '"':                      
            j = i + 1
            while j < n:
                if formula[j] == '"':
                    if j + 1 < n and formula[j + 1] == '"':   
                        j += 2
                        continue
                    break
                j += 1
            out.append(formula[i : j + 1])
            i = j + 1
            cross_sheet = False
            continue
        if ch == "'":                      
            j = formula.find("'", i + 1)
            j = n - 1 if j < 0 else j
            last_name = formula[i + 1 : j].replace("''", "'")
            out.append(formula[i : j + 1])
            i = j + 1
            continue
        if ch == "!":
            out.append(ch)
            i += 1
            cross_sheet = True             
            sheet_is_target = only_sheet is not None and last_name == only_sheet
            continue

        m = _TOKEN_RE.match(formula, i)
        if m:
            token = m.group(0)
            after = formula[m.end() : m.end() + 1]
            prev = formula[i - 1] if i else ""
            is_cell = bool(m.group(4))                     
            is_colonly = not is_cell and after == ":" or (not is_cell and prev == ":")
            
            
            tail_is_name = bool(after) and (after.isalnum() or after in "(_.")
            is_ref = is_cell or is_colonly
            if only_sheet is None:
                want = is_ref and not cross_sheet and not tail_is_name
            else:
                
                want = is_ref and cross_sheet and sheet_is_target and not tail_is_name
            out.append(transform(token) if want else token)
            if not (cross_sheet and after == ":"):
                last_name = token          
            i = m.end()
            if cross_sheet and after != ":":
                cross_sheet = False        
                sheet_is_target = False
            continue

        out.append(ch)
        i += 1
        
        
        
        
        if ch not in " ,():":
            cross_sheet = False
    return "".join(out)


def _shift_formula(formula: str, at: int) -> str:
    """插列位移:公式里列号 >= at 的引用整体右移一列。"""
    if at > 0:
        boundary = num_to_col(at)
        for match in _POSSIBLE_COLUMN_RE.finditer(formula):
            letters = (match[1] or match[2]).upper()
            if (len(letters), letters) >= (len(boundary), boundary):
                break
        else:
            return formula
    return _walk_formula(formula, lambda tok: _shift_ref(tok, at))




@dataclass
class CellWrite:
    """一次单元格写入。

    `value` 为 str 时写成 inlineStr(不碰 sharedStrings);为数字时写 `<v>`;
    `formula` 非空时写 `<f>` 并**清掉缓存值** —— 打开时由 Excel/WPS 重算。
    样式(`s`)一律沿用原格子:毛利率那种百分比格式就是靠这个保住的。
    """

    row: int
    col: int
    value: Any = None
    formula: Optional[str] = None
    style: Optional[str] = None


@dataclass
class InsertColumn:
    at: int
    writes: List[CellWrite] = field(default_factory=list)
    
    
    
    
    
    
    first_creatable_row: Optional[int] = None




def _assert_supported(xml: str) -> None:
    hit = [tag for tag in _UNSUPPORTED if tag in xml]
    if hit:
        raise SurgeryError(
            f"这张 sheet 里有本改写器没实现位移的结构: {', '.join(hit)}。"
            "宁可不写也不要写出一个半对的文件。"
        )


_ROW_ONLY_RANGE_RE = re.compile(r"^\$?(\d+):\$?(\d+)$")


def _normalize_ref_part(part: str) -> str:
    """把 WPS 写出来的纯行号区间 `2:307` 归一成合规的 `A2:XFD307`。

    OOXML 的 ST_Ref 必须带列字母,`2:307` 不合规范 —— openpyxl 解析 `<sortState ref="2:307">`
    直接抛 "Value does not match pattern",**连原件都读不了**(21 张里 DEMO-CE8B-UK 一张这样)。
    读不了就跑不了自校验,跑不了自校验就不能写。两者在 Excel 里完全等价,所以归一而不是拒绝。
    """
    m = _ROW_ONLY_RANGE_RE.match(part)
    return f"A{m.group(1)}:{num_to_col(MAX_COL)}{m.group(2)}" if m else part


def _shift_attrs(xml: str, at: int) -> str:
    """See the collaboration README for environment and data scope."""
    def repl(m: re.Match) -> str:
        name, value = m.group(1), m.group(2)
        parts = [_normalize_ref_part(p) for p in value.split() if p]
        return f'{name}="{_shift_sqref(" ".join(parts), at)}"'

    return _REF_ATTR_RE.sub(repl, xml)


def _col_range(tag: str) -> Optional[Tuple[int, int]]:
    mn = re.search(r'\bmin="(\d+)"', tag)
    mx = re.search(r'\bmax="(\d+)"', tag)
    return (int(mn.group(1)), int(mx.group(1))) if mn and mx else None


def _shift_cols_element(xml: str, at: int) -> str:
    """See the collaboration README for environment and data scope."""
    template: Optional[str] = None       

    def repl(m: re.Match) -> str:
        nonlocal template
        tag = m.group(0)
        rng = _col_range(tag)
        if not rng:
            return tag
        lo, hi = rng
        if lo <= at <= hi and template is None:
            template = tag
        new_lo = lo + 1 if lo >= at else lo
        new_hi = hi + 1 if hi >= at else hi
        mn = re.search(r'\bmin="(\d+)"', tag)
        tag = tag[: mn.start(1)] + str(new_lo) + tag[mn.end(1) :]
        mx = re.search(r'\bmax="(\d+)"', tag)
        return tag[: mx.start(1)] + str(new_hi) + tag[mx.end(1) :]

    shifted = _COL_RE.sub(repl, xml)

    block = re.search(r"<cols>(.*?)</cols>", shifted, re.DOTALL)
    if not block:
        return shifted          
    inner = block.group(1)
    if any((r := _col_range(t.group(0))) and r[0] <= at <= r[1]
           for t in _COL_RE.finditer(inner)):
        return shifted          
    if template is None:
        return shifted          

    new_tag = template
    mn = re.search(r'\bmin="(\d+)"', new_tag)
    new_tag = new_tag[: mn.start(1)] + str(at) + new_tag[mn.end(1) :]
    mx = re.search(r'\bmax="(\d+)"', new_tag)
    new_tag = new_tag[: mx.start(1)] + str(at) + new_tag[mx.end(1) :]

    
    tags = [t.group(0) for t in _COL_RE.finditer(inner)]
    pos = len(tags)
    for i, t in enumerate(tags):
        r = _col_range(t)
        if r and r[0] > at:
            pos = i
            break
    tags.insert(pos, new_tag)
    return shifted[: block.start(1)] + "".join(tags) + shifted[block.end(1) :]


def _shift_row_spans(xml: str, at: int) -> str:
    def repl(m: re.Match) -> str:
        lo, hi = int(m.group(2)), int(m.group(3))
        if hi >= at:
            hi += 1
        if lo > at:
            lo += 1
        return f"{m.group(1)}{lo}:{hi}{m.group(4)}"

    return _ROW_SPANS_RE.sub(repl, xml)


def _unescape(text: str) -> str:
    for ent, ch in _ENTITIES:
        text = text.replace(ent, ch)
    
    return _NUMERIC_ENTITY_RE.sub(
        lambda m: chr(int(m.group(1)[1:], 16) if m.group(1)[0] in "xX" else int(m.group(1))),
        text,
    )


def _reescape(text: str, *, quot: bool, apos: bool) -> str:
    """按原文的转义风格还原。`"` 在元素文本里本可以不转义,但 Excel 写的是 `&quot;`,
    照着来能让改完的 XML 和原文尽量只差该差的地方。"""
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if quot:
        text = text.replace('"', "&quot;")
    if apos:
        text = text.replace("'", "&apos;")
    return text


def _shift_formulas(xml: str, at: int) -> str:
    def repl(m: re.Match) -> str:
        raw = m.group("body")
        if raw is None:
            return m.group(0)          
        shifted = _shift_formula(_unescape(raw), at)
        body = _reescape(shifted, quot="&quot;" in raw, apos="&apos;" in raw)
        whole = m.group(0)
        head = whole[: whole.index(">") + 1]
        return f"{head}{body}</f>"

    return _F_RE.sub(repl, xml)


def _shift_cells(xml: str, at: int) -> str:
    def repl(m: re.Match) -> str:
        return f"{m.group(1)}{_shift_col_letters(m.group(2), at)}{m.group(3)}{m.group(4)}"

    return _CELL_RE.sub(repl, xml)


def _shift_xm_sqref(xml: str, at: int) -> str:
    def repl(m: re.Match) -> str:
        return f"{m.group(1)}{_shift_sqref(m.group(2), at)}{m.group(3)}"

    return _XM_SQREF_RE.sub(repl, xml)


def _escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _cell_xml(row: int, col: int, write: CellWrite, style: Optional[str]) -> str:
    ref = f"{num_to_col(col)}{row}"
    s_attr = f' s="{style}"' if style else ""
    if write.formula:
        return f'<c r="{ref}"{s_attr}><f>{_escape(write.formula.lstrip("="))}</f></c>'
    value = write.value
    if value is None or value == "":
        return f'<c r="{ref}"{s_attr}/>'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}"{s_attr}><v>{value}</v></c>'
    return f'<c r="{ref}"{s_attr} t="inlineStr"><is><t xml:space="preserve">{_escape(value)}</t></is></c>'




_ROW_BLOCK_RE = re.compile(r'<row\b[^>]*?\br="(\d+)"[^>]*?(?:/>|>.*?</row>)', re.DOTALL)


def _apply_writes(
    xml: str, writes: Iterable[CellWrite], first_creatable_row: Optional[int] = None
) -> str:
    """把写入落到对应 `<row>` 里:有格子就换掉,没有就按列序插进去。

    目标行在 XML 里不存在时:行号 >= `first_creatable_row` 就补建这一行,否则抛错。
    """
    by_row: Dict[int, List[CellWrite]] = {}
    for w in writes:
        by_row.setdefault(w.row, []).append(w)
    if not by_row:
        return xml

    def repl(m: re.Match) -> str:
        row_no = int(m.group(1))
        pending = by_row.pop(row_no, None)
        if not pending:
            return m.group(0)
        block = m.group(0)
        if block.endswith("/>"):                      
            block = block[:-2] + "></row>"
        head, body = block.split(">", 1)
        body = body[: -len("</row>")]

        cells: List[Tuple[int, str]] = []
        for cm in re.finditer(r'<c\b[^>]*?(?:/>|>.*?</c>)', body, re.DOTALL):
            rm = re.search(r'\br="([A-Z]{1,3})(\d+)"', cm.group(0))
            if rm:
                cells.append((col_to_num(rm.group(1)), cm.group(0)))

        existing = {c: x for c, x in cells}
        for w in pending:
            style = None
            old = existing.get(w.col)
            if old:
                sm = re.search(r'\bs="(\d+)"', old)
                style = sm.group(1) if sm else None
            existing[w.col] = _cell_xml(row_no, w.col, w, w.style if w.style is not None else style)

        body = "".join(existing[c] for c in sorted(existing))
        return f"{head}>{body}</row>"

    out = _ROW_BLOCK_RE.sub(repl, xml)
    if by_row:
        floor = first_creatable_row
        too_high = [r for r in by_row if floor is None or r < floor]
        if too_high:
            raise SurgeryError(
                f"要写的行在 sheet 里不存在: {sorted(too_high)[:10]} —— 不凭空造行,先确认表结构"
            )
        out = _insert_missing_rows(out, by_row)
    return out


_SHEETDATA_END = "</sheetData>"


def _insert_missing_rows(xml: str, by_row: Dict[int, List[CellWrite]]) -> str:
    """给 XML 里**压根没有 `<row>` 标签**的行补一个,再把格子放进去。

    整行都空的时候 Excel 干脆不写这一行 —— DEMO-9C5B-UK 的第 88 行就是这样(89 行同样空,
    却因为设过行高而留着标签)。而 `zero_fill` 是「整列空白替换成 0」,逐行都要写,
    于是撞上「这一行不存在」。影刀走 Excel COM,写空行会自动建行,所以这里补建才是对齐它。

    只补**数据行**:`<sheetData>` 里按 r 升序插进去,新行不带样式(原本就没有可继承的)。
    """
    end = xml.find(_SHEETDATA_END)
    if end < 0:
        raise SurgeryError("sheet XML 里没有 </sheetData>,结构不认得,不写这个文件")

    
    anchors = [(int(m.group(1)), m.end()) for m in _ROW_BLOCK_RE.finditer(xml[:end])]

    
    
    groups: Dict[int, List[int]] = {}
    for row_no in sorted(by_row):
        prev = [pos for n, pos in anchors if n < row_no]
        groups.setdefault(max(prev) if prev else end, []).append(row_no)

    def block_of(row_no: int) -> str:
        cells = {w.col: _cell_xml(row_no, w.col, w, None) for w in by_row[row_no]}
        return f'<row r="{row_no}">' + "".join(cells[c] for c in sorted(cells)) + "</row>"

    
    for pos in sorted(groups, reverse=True):
        chunk = "".join(block_of(r) for r in groups[pos])
        xml = xml[:pos] + chunk + xml[pos:]
    return xml


def _insert_blank_column(xml: str, at: int) -> str:
    """在每一行的第 `at` 列位置补一个继承原 `at` 列样式的空格子(位移已经做完了)。

    位移之后原来的 `at` 列跑到了 `at+1`,拿它当样式模板 —— 等价于影刀的「粘贴格式」。
    """
    
    
    
    template_re = re.compile(
        r'<c\b[^>]*\br="%s\d+"[^>]*?(?:/>|>.*?</c>)' % num_to_col(at + 1),
        re.DOTALL,
    )

    def repl(m: re.Match) -> str:
        block = m.group(0)
        row_no = int(m.group(1))
        if block.endswith("/>"):
            return block                                    
        head, body = block.split(">", 1)
        body = body[: -len("</row>")]
        template = template_re.search(body)
        style = None
        if template:
            sm = re.search(r'\bs="(\d+)"', template.group(0))
            style = sm.group(1) if sm else None
        new_cell = _cell_xml(row_no, at, CellWrite(row=row_no, col=at), style)
        idx = body.find('<c r="%s%d"' % (num_to_col(at + 1), row_no))
        if idx < 0:
            
            pos, cursor = len(body), 0
            for cm in re.finditer(r'<c\b[^>]*?(?:/>|>.*?</c>)', body, re.DOTALL):
                rm = re.search(r'\br="([A-Z]{1,3})\d+"', cm.group(0))
                if rm and col_to_num(rm.group(1)) > at:
                    pos = cm.start()
                    break
                cursor = cm.end()
            else:
                pos = cursor
            idx = pos
        return f"{head}>{body[:idx]}{new_cell}{body[idx:]}</row>"

    return _ROW_BLOCK_RE.sub(repl, xml)



















_SHARED_MASTER_RE = re.compile(
    r'<c\b[^>]*?\br="([A-Z]+)(\d+)"[^>]*?>\s*<f\b([^>]*?\bt="shared"[^>]*?\bsi="(\d+)"[^>]*?)(?<!/)>(.*?)</f>',
    re.DOTALL,
)
_SHARED_SLAVE_RE = re.compile(
    r'(<c\b[^>]*?\br="([A-Z]+)(\d+)"[^>]*?>\s*)<f\b([^>]*?\bt="shared"[^>]*?\bsi="(\d+)"[^>]*?)/>',
    re.DOTALL,
)


def _offset_ref(ref: str, dcol: int, drow: int) -> str:
    """平移一个 A1 引用。`$` 锁住的那一维不动 —— 共享公式就是靠这个区分相对/绝对的。"""
    m = re.fullmatch(r"(\$?)([A-Z]{1,3})?(\$?)(\d*)", ref)
    if not m or (not m.group(2) and not m.group(4)):
        return ref
    d1, letters, d2, digits = m.groups()
    if letters and not d1:
        num = col_to_num(letters) + dcol
        if 1 <= num <= MAX_COL:
            letters = num_to_col(num)
    if digits and not d2:
        row = int(digits) + drow
        if row >= 1:
            digits = str(row)
    return f"{d1}{letters or ''}{d2}{digits}"


def _offset_formula(formula: str, dcol: int, drow: int) -> str:
    """把公式整体平移 (dcol, drow)。跳过的东西和 `_shift_formula` 完全一致:
    字符串字面量、别的 sheet 的引用、函数名与已定义名称。"""
    return _walk_formula(formula, lambda tok: _offset_ref(tok, dcol, drow))


def _unshare_touched_groups(xml: str, writes: Iterable["CellWrite"]) -> str:
    targets = {f"{num_to_col(w.col)}{w.row}" for w in writes}
    if not targets:
        return xml

    
    masters: Dict[str, Tuple[int, int, str, bool]] = {}
    for m in _SHARED_MASTER_RE.finditer(xml):
        letters, row_s, attrs, si, body = m.groups()
        cell = f"{letters}{row_s}"
        masters[si] = (col_to_num(letters), int(row_s), _unescape(body), cell in targets)

    doomed = {si for si, (_, _, _, hit) in masters.items() if hit}
    if not doomed:
        return xml

    
    def slave(m: re.Match) -> str:
        head, letters, row_s, attrs, si = m.groups()
        if si not in doomed:
            return m.group(0)
        mcol, mrow, text, _ = masters[si]
        moved = _offset_formula(text, col_to_num(letters) - mcol, int(row_s) - mrow)
        return f"{head}<f>{_reescape(moved, quot=True, apos=False)}</f>"

    xml = _SHARED_SLAVE_RE.sub(slave, xml)

    
    def master(m: re.Match) -> str:
        letters, row_s, attrs, si, body = m.groups()
        if si not in doomed:
            return m.group(0)
        whole = m.group(0)
        head = whole[: whole.index("<f")]
        return f"{head}<f>{body}</f>"

    return _SHARED_MASTER_RE.sub(master, xml)


def transform_sheet_xml(xml: str, plan: InsertColumn) -> str:
    _assert_supported(xml)
    at = plan.at
    xml = _shift_formulas(xml, at)      
    xml = _shift_cells(xml, at)
    xml = _shift_row_spans(xml, at)
    xml = _shift_cols_element(xml, at)
    xml = _shift_xm_sqref(xml, at)
    xml = _shift_attrs(xml, at)
    xml = _insert_blank_column(xml, at)
    
    xml = _unshare_touched_groups(xml, plan.writes)
    xml = _apply_writes(xml, plan.writes, plan.first_creatable_row)
    return xml




def sheet_part_name(zf: zipfile.ZipFile, sheet_name: str) -> str:
    """See the collaboration README for environment and data scope."""
    wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
    m = re.search(
        r'<sheet[^>]*\bname="%s"[^>]*\br:id="(rId\d+)"' % re.escape(sheet_name), wb_xml
    )
    if not m:
        raise SurgeryError(f"工作簿里没有名为「{sheet_name}」的 sheet")
    rid = m.group(1)
    rels = zf.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    rm = re.search(r'<Relationship[^>]*\bId="%s"[^>]*\bTarget="([^"]+)"' % rid, rels)
    if not rm:
        rm = re.search(r'<Relationship[^>]*\bTarget="([^"]+)"[^>]*\bId="%s"' % rid, rels)
    if not rm:
        raise SurgeryError(f"「{sheet_name}」的 rels 里找不到 {rid}")
    target = rm.group(1).lstrip("/")
    return target if target.startswith("xl/") else "xl/" + target


def all_sheet_parts(zf: zipfile.ZipFile) -> Dict[str, str]:
    """→ {部件名: sheet 名}。靠 workbook.xml + rels 对起来,和 `sheet_part_name` 同一套依据。"""
    wb = zf.read("xl/workbook.xml").decode("utf-8")
    rels = zf.read("xl/_rels/workbook.xml.rels").decode("utf-8")
    rid2tgt: Dict[str, str] = {}
    for m in re.finditer(r"<Relationship\b[^>]*/>", rels):
        tag = m.group(0)
        rid = re.search(r'\bId="([^"]+)"', tag)
        tgt = re.search(r'\bTarget="([^"]+)"', tag)
        if rid and tgt:
            rid2tgt[rid.group(1)] = tgt.group(1)
    out: Dict[str, str] = {}
    for m in re.finditer(r"<sheet\b[^>]*/>", wb):
        tag = m.group(0)
        name = re.search(r'\bname="([^"]*)"', tag)
        rid = re.search(r'\br:id="([^"]+)"', tag)
        if not (name and rid):
            continue
        target = rid2tgt.get(rid.group(1), "").lstrip("/")
        if target:
            out[target if target.startswith("xl/") else "xl/" + target] = name.group(1)
    return out


def _shift_refs_to_sheet(xml: str, target_sheet: str, at: int) -> str:
    """See the collaboration README for environment and data scope."""
    
    
    if "<f" not in xml or "!" not in xml:
        return xml
    if (target_sheet not in xml and "&#" not in xml
            and not any(char in target_sheet for char in "&<>\"'")):
        return xml

    def repl(m: re.Match) -> str:
        raw = m.group("body")
        if raw is None:
            return m.group(0)
        plain = _unescape(raw)
        if f"{target_sheet}!" not in plain and f"{target_sheet}'!" not in plain:
            return m.group(0)
        shifted = _walk_formula(
            plain, lambda tok: _shift_ref(tok, at), only_sheet=target_sheet
        )
        body = _reescape(shifted, quot="&quot;" in raw, apos="&apos;" in raw)
        whole = m.group(0)
        head = whole[: whole.index(">") + 1]
        return f"{head}{body}</f>"

    return _F_RE.sub(repl, xml)


def _shift_defined_names(xml: str, target_sheet: str, at: int) -> str:
    """workbook.xml 里的 `<definedName>` 同理 —— `_xlnm._FilterDatabase` 指的就是筛选区域。"""
    def repl(m: re.Match) -> str:
        head, body, tail = m.group(1), m.group(2), m.group(3)
        plain = _unescape(body)          
        if f"{target_sheet}!" not in plain and f"{target_sheet}'!" not in plain:
            return m.group(0)
        shifted = _walk_formula(
            plain, lambda tok: _shift_ref(tok, at), only_sheet=target_sheet
        )
        return head + _reescape(shifted, quot="&quot;" in body, apos="&apos;" in body) + tail

    return re.sub(r"(<definedName\b[^>]*>)(.*?)(</definedName>)", repl, xml, flags=re.DOTALL)






_COMMENT_REF_RE = re.compile(r'(<comment\b[^>]*?\bref=")([A-Z]+\d+)(")')
_VML_COLUMN_RE = re.compile(r"(<x:Column>)(\d+)(</x:Column>)")


def comment_parts_of(zf: zipfile.ZipFile, sheet_part: str) -> Tuple[str, ...]:
    """这个 sheet 自己的 comments / vmlDrawing 部件(别的 sheet 的批注不能碰)。

    一个工作簿里常有多份 comments1..N.xml,按 sheet 的 rels 认领 —— 按编号猜会串台。
    """
    rels_name = sheet_part.replace("xl/worksheets/", "xl/worksheets/_rels/") + ".rels"
    try:
        rels = zf.read(rels_name).decode("utf-8")
    except KeyError:
        return ()
    out: List[str] = []
    for m in re.finditer(r"<Relationship\b[^>]*/>", rels):
        tgt = re.search(r'\bTarget="([^"]+)"', m.group(0))
        if not tgt:
            continue
        raw = tgt.group(1)
        low = raw.lower()
        if "comments" not in low and "vmldrawing" not in low:
            continue
        
        path = raw.lstrip("/")
        if not path.startswith("xl/"):
            path = "xl/" + path.replace("../", "")
        out.append(path)
    return tuple(out)


def _shift_comment_anchors(xml: str, at: int) -> str:
    """`<comment ref="MS2">` 的列跟着插列走。"""
    return _COMMENT_REF_RE.sub(
        lambda m: f"{m.group(1)}{_shift_ref(m.group(2), at)}{m.group(3)}", xml
    )


def _shift_vml_anchors(xml: str, at: int) -> str:
    """vml 里的 `<x:Column>` 是 **0-based** 列号 —— 判断时要 +1 再跟 `at` 比。"""
    def repl(m: re.Match) -> str:
        col0 = int(m.group(2))
        if col0 + 1 >= at and col0 + 1 < MAX_COL:
            col0 += 1
        return f"{m.group(1)}{col0}{m.group(3)}"

    return _VML_COLUMN_RE.sub(repl, xml)


def _patch_comment_part(path: str, xml: str, at: int) -> str:
    """按部件类型挑位移规则。两份都归这一个入口,省得调用方各记一套。"""
    low = path.lower()
    if "vmldrawing" in low:
        return _shift_vml_anchors(xml, at)
    if "comments" in low:
        return _shift_comment_anchors(xml, at)
    return xml


def rewrite_workbook(src: Path, dst: Path, sheet_name: str, plan: InsertColumn) -> str:
    """See the collaboration README for environment and data scope."""
    src, dst = Path(src), Path(dst)
    with zipfile.ZipFile(src) as zin:
        part = sheet_part_name(zin, sheet_name)
        src_xml = zin.read(part).decode("utf-8")
        new_xml = transform_sheet_xml(src_xml, plan)
        others = {p: n for p, n in all_sheet_parts(zin).items() if p != part}
        patched: Dict[str, bytes] = {}
        for other_part in others:
            try:
                raw = zin.read(other_part).decode("utf-8")
            except (KeyError, UnicodeDecodeError):
                continue
            fixed = _shift_refs_to_sheet(raw, sheet_name, plan.at)
            if fixed != raw:
                patched[other_part] = fixed.encode("utf-8")
        for cpart in comment_parts_of(zin, part):
            try:
                raw = zin.read(cpart).decode("utf-8")
            except (KeyError, UnicodeDecodeError):
                continue
            fixed = _patch_comment_part(cpart, raw, plan.at)
            if fixed != raw:
                patched[cpart] = fixed.encode("utf-8")

        wb_raw = zin.read("xl/workbook.xml").decode("utf-8")
        wb_fixed = _shift_defined_names(wb_raw, sheet_name, plan.at)
        if wb_fixed != wb_raw:
            patched["xl/workbook.xml"] = wb_fixed.encode("utf-8")

        tmp = dst.with_suffix(dst.suffix + ".part")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename == "xl/calcChain.xml":
                    continue
                if item.filename == part:
                    data = new_xml.encode("utf-8")
                elif item.filename in patched:
                    data = patched[item.filename]
                else:
                    data = zin.read(item.filename)
                zout.writestr(item, data)
    shutil.move(str(tmp), str(dst))
    return src_xml




def _read_sheet_xml(src: Path, sheet_name: str) -> str:
    with zipfile.ZipFile(src) as zin:
        return zin.read(sheet_part_name(zin, sheet_name)).decode("utf-8")


def _needs_ref_normalization(xml: str) -> bool:
    return any(
        _normalize_ref_part(part) != part
        for m in _REF_ATTR_RE.finditer(xml)
        for part in m.group(2).split()
    )


def _normalized_copy(src: Path, sheet_name: str) -> Path:
    """只把 `_normalize_ref_part` 那类不合规范的 ref 归一,**不做任何位移**,写到一个临时文件。
    供读布局与自校验当基准用,原件不修改,临时副本不交付。"""
    
    
    handle, name = tempfile.mkstemp(prefix="amz-daily-sheet-baseline-", suffix=".xlsx")
    os.close(handle)
    dst = Path(name)
    with zipfile.ZipFile(src) as zin:
        part = sheet_part_name(zin, sheet_name)
        xml = zin.read(part).decode("utf-8")
        fixed = _REF_ATTR_RE.sub(
            lambda m: '%s="%s"' % (
                m.group(1),
                " ".join(_normalize_ref_part(p) for p in m.group(2).split() if p),
            ),
            xml,
        )
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = fixed.encode("utf-8") if item.filename == part else zin.read(item.filename)
                zout.writestr(item, data)
    return dst


def _cell_key(cell) -> Any:
    """比较用的取值。公式取原文,值取原值;`None` 与空串都归一成 None。"""
    v = cell.value
    return None if v == "" else v


def verify_insert(
    src: Path,
    dst: Path,
    sheet_name: str,
    plan: InsertColumn,
    *,
    max_report: int = 8,
    src_sheet_xml: Optional[str] = None,
) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    from contextlib import closing
    from .value_reader import iter_value_rows, load_value_workbook
    from openpyxl.worksheet.formula import ArrayFormula

    at = plan.at
    written = {(w.row, w.col) for w in plan.writes}

    
    
    
    
    
    
    
    
    
    baseline, temp_baseline = Path(src), None
    probe = src_sheet_xml if src_sheet_xml is not None else _read_sheet_xml(Path(src), sheet_name)
    if _needs_ref_normalization(probe):
        temp_baseline = _normalized_copy(Path(src), sheet_name)
        baseline = temp_baseline

    wb_src = load_value_workbook(baseline, sheet_name)
    wb_dst = load_value_workbook(dst, sheet_name)
    try:
        if wb_src.sheetnames != wb_dst.sheetnames:
            raise SurgeryError(f"sheet 列表变了: {wb_src.sheetnames} -> {wb_dst.sheetnames}")
        ws_src, ws_dst = wb_src[sheet_name], wb_dst[sheet_name]

        mismatches: List[str] = []
        checked = 0
        
        
        try:
            with closing(iter_value_rows(ws_src)) as rows_src, closing(iter_value_rows(ws_dst)) as rows_dst:
                src_row, dst_row = next(rows_src, None), next(rows_dst, None)
                while src_row is not None or dst_row is not None:
                    row_no = min(r[0] for r in (src_row, dst_row) if r is not None)
                    expected, actual = {}, {}
                    if src_row is not None and src_row[0] == row_no:
                        expected = {col + 1 if col >= at else col: value
                                    for col, value in src_row[1].items()}
                        src_row = next(rows_src, None)
                    if dst_row is not None and dst_row[0] == row_no:
                        actual = dst_row[1]
                        dst_row = next(rows_dst, None)
                    for target in sorted(expected.keys() | actual.keys()):
                        if (row_no, target) in written:
                            continue
                        want, have = expected.get(target), actual.get(target)
                        if isinstance(want, str) and want.startswith("="):
                            want = _shift_formula(want, at)
                        elif isinstance(want, ArrayFormula):
                            want = _shift_array_formula(want, at)
                            have = _shift_array_formula(have, 0) if isinstance(have, ArrayFormula) else have
                        checked += 1
                        if want != have:
                            mismatches.append(
                                f"{sheet_name}!{num_to_col(target)}{row_no}: {want!r} != {have!r}"
                            )
                            if len(mismatches) > max_report:
                                break
                    if len(mismatches) > max_report:
                        break
        except Exception as exc:  # noqa: BLE001
            raise SurgeryError(f"读不了工作表做比对({type(exc).__name__}: {exc}),这个文件不能写") from exc

        if mismatches:
            raise SurgeryError(
                "位移自校验没过,文件不能用。前几条:\n  " + "\n  ".join(mismatches[:max_report])
            )
    finally:
        wb_src.close()
        wb_dst.close()
        if temp_baseline is not None and temp_baseline.exists():
            temp_baseline.unlink()

    
    
    
    
    
    patched_parts = 0
    with zipfile.ZipFile(src) as zs, zipfile.ZipFile(dst) as zd:
        part = sheet_part_name(zs, sheet_name)
        names_s = {i.filename for i in zs.infolist()} - {"xl/calcChain.xml"}
        names_d = {i.filename for i in zd.infolist()}
        if names_s != names_d:
            lost = sorted(names_s - names_d)
            raise SurgeryError(f"部件丢了 {len(lost)} 个(图片就是这么没的): {lost[:10]}")
        other_sheets = {p for p in all_sheet_parts(zs) if p != part}
        comment_parts = set(comment_parts_of(zs, part))
        
        
        
        
        crc_s = {i.filename: (i.CRC, i.file_size) for i in zs.infolist()}
        crc_d = {i.filename: (i.CRC, i.file_size) for i in zd.infolist()}
        for name in sorted(names_s):
            if name == part:
                continue
            if crc_s[name] == crc_d[name]:
                continue
            a, b = zs.read(name), zd.read(name)
            if a == b:
                continue
            if name in other_sheets:
                want = _shift_refs_to_sheet(a.decode("utf-8"), sheet_name, at).encode("utf-8")
            elif name in comment_parts:
                want = _patch_comment_part(name, a.decode("utf-8"), at).encode("utf-8")
            elif name == "xl/workbook.xml":
                want = _shift_defined_names(a.decode("utf-8"), sheet_name, at).encode("utf-8")
            else:
                raise SurgeryError(f"不该动的部件被改了: {name}")
            if want != b:
                raise SurgeryError(
                    f"{name} 的改动超出了「只位移指向「{sheet_name}」的引用」这个范围,不能写"
                )
            patched_parts += 1

    return {"cells_checked": checked, "parts_checked": len(names_s),
            "cross_sheet_parts_patched": patched_parts}
