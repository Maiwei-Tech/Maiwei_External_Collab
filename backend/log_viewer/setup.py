"""log_viewer.setup — 后端文件日志基础设施。

历史现状:后端原本完全不落盘,只 print() 到控制台,且 uvicorn access_log=False。
为支持「网站日志在线查看」,这里给 root logger 挂一个轮转文件 handler,把所有
经 logging 发出的记录(含 RequestLogMiddleware 的访问行与异常栈)写到 logs/app.log。

不接管现有 print():print 仍只到控制台(范围决策)。
"""
import logging
import os
from concurrent_log_handler import ConcurrentRotatingFileHandler
from pathlib import Path


LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LOG_FILENAME = "app.log"
LOG_FILE = LOG_DIR / LOG_FILENAME






_MAX_BYTES = 5 * 1024 * 1024
_BACKUP_COUNT = int(os.environ.get("LOG_BACKUP_COUNT", "30"))  


_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"

_configured = False


def setup_logging() -> None:
    """幂等:给 root logger 装文件 + 控制台 handler。多次调用只生效一次。"""
    global _configured
    if _configured:
        return

    os.makedirs(LOG_DIR, exist_ok=True)

    formatter = logging.Formatter(_FORMAT)

    file_handler = ConcurrentRotatingFileHandler(
        LOG_FILE,
        maxBytes=_MAX_BYTES,
        backupCount=_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.WARNING)  

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(file_handler)
    root.addHandler(console_handler)

    _configured = True
