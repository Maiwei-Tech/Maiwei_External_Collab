"""只读检查运行环境的雅典娜通知能力；不发消息、不写数据库、不输出凭据。

在服务使用的 Python/环境中执行：python -m digital_work.check_notifications
"""
import json

from config import config
from digital_work.notifications import IdentityVerificationError, verified_client
from feishu.client import FeishuNotConfigured, EXPECTED_ATHENA_BOT_NAME as EXPECTED_BOT_NAME


def check():
    cfg = config.get('feishu') or {}
    configured = lambda value: bool(value and not str(value).startswith('REPLACE_ME'))
    result = {
        'enabled': bool(cfg.get('enabled')),
        'expected_bot_name': EXPECTED_BOT_NAME,
        'expected_bot_name_configured': (cfg.get('bot_name') or EXPECTED_BOT_NAME) == EXPECTED_BOT_NAME,
        'app_id_configured': configured(cfg.get('app_id')),
        'app_secret_configured': configured(cfg.get('app_secret')),
        'identity_verified': False,
        'messages_sent': 0,
    }
    try:
        verified_client()
        result['identity_verified'] = True
    except (FeishuNotConfigured, IdentityVerificationError) as exc:
        result['error'] = str(exc)
    except Exception as exc:
        result['error'] = '身份接口连接或响应异常'
        result['error_type'] = type(exc).__name__
    return result


if __name__ == '__main__':
    report = check()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report['identity_verified'] else 1)
