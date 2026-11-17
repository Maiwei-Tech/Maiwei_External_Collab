"""飞书 / Lark 云文档链接的类型识别(纯函数,零依赖,可单测)。

只看 URL 路径首段判定,不强制 feishu/lark 域名;识别不出或非法 → "link"。

后端是权威:收录 / 更新文档时用 detect_doc_type 算出 doc_type 存库。
前端有一份等价实现(`src/views/document-center/logic/docType.ts`),
两份必须保持**同一映射与同一边界**、共享同一套测试用例,防止漂移。
"""

from urllib.parse import urlparse


VALID_DOC_TYPES = [
    "docx",
    "docs",
    "sheets",
    "base",
    "wiki",
    "file",
    "mindnotes",
    "slides",
    "link",
]


DOC_TYPE_LABELS = {
    "docx": "文档",
    "docs": "文档",
    "sheets": "表格",
    "base": "多维表格",
    "wiki": "知识库",
    "file": "文件",
    "mindnotes": "思维笔记",
    "slides": "幻灯片",
    "link": "链接",
}


_SEGMENT_MAP = {
    "docx": "docx",
    "docs": "docs",
    "doc": "docs",
    "sheets": "sheets",
    "base": "base",
    "bitable": "base",
    "wiki": "wiki",
    "file": "file",
    "mindnotes": "mindnotes",
    "slides": "slides",
}


def detect_doc_type(url: str) -> str:
    """从飞书文档 URL 识别类型;识别不出或非法返回 "link"。

    规则:必须 http(s);取 path 第一段(urlparse 已去掉 query/fragment),
    小写后查表;无段或不在表里 → "link"。
    """
    if not url:
        return "link"
    u = url.strip()
    low = u.lower()
    if not (low.startswith("http://") or low.startswith("https://")):
        return "link"
    try:
        path = urlparse(u).path
    except Exception:
        return "link"
    segments = [s for s in path.split("/") if s]
    if not segments:
        return "link"
    return _SEGMENT_MAP.get(segments[0].lower(), "link")
