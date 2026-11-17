"""先打开发票再开始响应，保留期清理 unlink 后仍可完成正在进行的下载。"""
import os
import sys
from pathlib import Path

from fastapi import HTTPException
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MISSING_INVOICE_HINT = "成功回传审批的本地发票保留30天；如已成功回传，请到原审批查看附件。"
MISSING_INVOICE_MESSAGE = "本地发票文件不存在，可能尚未保存或已不可用。" + MISSING_INVOICE_HINT


class _InvoiceResponse(FileResponse):
    def __init__(self, source, path, filename):
        self.source = source
        
        
        protected = f"/proc/self/fd/{source.fileno()}" if sys.platform == "linux" else path
        super().__init__(protected, filename=filename, media_type=XLSX_MIME,
                         stat_result=os.fstat(source.fileno()), background=BackgroundTask(source.close))

    async def __call__(self, scope, receive, send):
        if "http.response.pathsend" in scope.get("extensions", {}):
            
            scope = {**scope, "extensions": {key: value for key, value in scope["extensions"].items()
                                             if key != "http.response.pathsend"}}
        try:
            await super().__call__(scope, receive, send)
        finally:
            
            self.source.close()


def invoice_response(path, filename=None):
    path = Path(path)
    try:
        source = path.open("rb")
    except FileNotFoundError:
        raise HTTPException(404, MISSING_INVOICE_MESSAGE) from None
    try:
        return _InvoiceResponse(source, path, filename or path.name)
    except Exception:
        source.close()
        raise
