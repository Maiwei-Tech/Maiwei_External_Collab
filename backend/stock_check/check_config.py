"""网站库存离线预检：python -m stock_check.check_config；不监听或访问上游。"""
import argparse
import logging

from stock_check.core import stock_convert
from stock_check.settings import SettingsError, load_config

logger = logging.getLogger(__name__)


def preflight():
    """只导入依赖并验证版本；供无私有配置的部署预检调用。"""
    import openpyxl
    if tuple(map(int, openpyxl.__version__.split("."))) < (3, 1, 5):
        raise SettingsError("网站库存查询需要 openpyxl 3.1.5 以上")
    import Crypto.Cipher.AES  # noqa: F401
    import pymysql  # noqa: F401
    import socks  # noqa: F401
    import xlrd  # noqa: F401


def main(argv=None):
    parser = argparse.ArgumentParser(description="门户网站库存查询离线预检")
    parser.add_argument("--check", action="store_true", help="只检查配置、依赖、转换程序；不访问上游或数据库")
    parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        preflight()
        from config import config
        cfg = load_config(portal_config=config)
        exe = stock_convert.find_soffice(cfg["soffice"])
        if stock_convert.calc_missing(exe):
            raise stock_convert.ConvertError("LibreOffice 缺少表格组件 Calc")
    except SettingsError as exc:
        logger.error("event=stock_query.config.invalid reason=%s", exc)
        return 1
    except stock_convert.ConvertError:
        logger.error("event=stock_query.config.invalid reason=LibreOffice_不可用或缺少_Calc")
        return 1
    except ImportError as exc:
        logger.error("event=stock_query.config.invalid missing_dependency=%s", exc.name)
        return 1
    except (OSError, UnicodeError, ValueError) as exc:
        logger.error("event=stock_query.config.invalid error_type=%s", type(exc).__name__)
        return 1
    logger.info("event=stock_query.config.valid phone_fingerprint_verified=true")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
