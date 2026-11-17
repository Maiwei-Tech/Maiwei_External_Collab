"""
配置加载模块

优先级：环境变量 > config.yaml > 默认值

A.1.5: 顶部 _load_dotenv_simple() 把 backend/.env 里的键值灌进 os.environ
(零依赖,标准库实现).这样 JWT_SECRET_KEY 等 secret 可写 .env(已 .gitignore),
不需要进 yaml(yaml 已入 git,写 secret 会泄漏).
"""

import json
import os
import yaml
from pathlib import Path
from typing import Dict, Any


BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / 'config.yaml'
DOTENV_PATH = BASE_DIR / '.env'


def _load_dotenv_simple(path: Path) -> None:
    """把 .env 文件的 KEY=VALUE 行灌进 os.environ.

    不覆盖已存在的 env (真 env 优先级 > .env 文件).
    支持: 注释行 (#开头) / 空行 / KEY=VALUE / KEY="VALUE" / KEY='VALUE'.
    """
    if not path.exists():
        return
    try:
        for line in path.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, _, v = line.partition('=')
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    except Exception as e:
        print(f"加载 .env 失败 (跳过): {e}")











_load_dotenv_simple(BASE_DIR / '.env.local')
_load_dotenv_simple(DOTENV_PATH)


def load_config() -> Dict[str, Any]:
    config = {
        
        'digital_work': {'coordinator_user_id': int(os.getenv('DIGITAL_WORK_COORDINATOR_USER_ID', '79'))},
        'database': {
            'host': os.getenv('DB_HOST', 'localhost'),
            'port': int(os.getenv('DB_PORT', 3306)),
            'username': os.getenv('DB_USER', 'root'),
            'password': os.getenv('DB_PASSWORD', ''),
            'database': os.getenv('DB_NAME', 'test'),
        },
        'app': {
            'host': '0.0.0.0',
            'port': 8000,
        },
        'auth': {
            
            
            'jwt_secret_key': os.getenv('JWT_SECRET_KEY'),
            'jwt_algorithm': 'HS256',
            'jwt_access_token_expire_minutes': 60,
        },
    }

    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                yaml_config = yaml.safe_load(f)
                if yaml_config:
                    
                    
                    
                    
                    
                    
                    
                    
                    for key in ['database', 'app', 'auth', 'cors', 'warehouse_bi',
                                'board_db', 'business_db', 'lingxing_db', 'lingxing_openapi', 'prompt_gen', 'feishu', 'feishu_ops', 'feishu_yyzj', 'listing',
                                'product_ops', 'erp_purchase_plans', 'erp_purchase_orders', 'erp_product_info', 'permission', 'image_search',
                                'purchase_warehouse', 'restock_alert', 'restock_tracking', 'weekly_forecast', 'yingdao', 'stock_check',
                                'suggestions', 'market_cycle', 'purchase_plan_sheet', 'clearance_bi',
                                'amz_daily_sheet', 'amz_business_orders', 'data_freshness', 'db_watchdog', 'logistics_analysis', 'fba_tax_upload', 'store_lifecycle']:
                        if key in yaml_config and yaml_config[key]:
                            config[key] = {**config.get(key, {}), **yaml_config[key]}
        except Exception as e:
            print(f"加载 config.yaml 失败: {e}")

    
    lifecycle_file = os.getenv('STORE_LIFECYCLE_CONFIG_FILE')
    if lifecycle_file is not None:
        path = Path(lifecycle_file)
        if not path.is_absolute():
            raise RuntimeError('STORE_LIFECYCLE_CONFIG_FILE 须为绝对路径')
        try:
            document = yaml.safe_load(path.read_text(encoding='utf-8-sig'))
        except (OSError, UnicodeError, yaml.YAMLError):
            raise RuntimeError('无法读取或解析店铺全周期配置文件') from None
        if not isinstance(document, dict) or not isinstance(document.get('store_lifecycle'), dict):
            raise RuntimeError('店铺全周期配置文件缺少有效的 store_lifecycle 配置段')
        config['store_lifecycle'] = document['store_lifecycle']

    lifecycle = config.get('store_lifecycle', {})
    categories = lifecycle.get('expense_categories', [])
    if not isinstance(categories, list):
        raise RuntimeError('store_lifecycle.expense_categories 须为类别列表')
    for section in [lifecycle, lifecycle.get('nurture_rules', {}), *categories]:
        if not isinstance(section, dict):
            raise RuntimeError('店铺全周期配置段、养店规则和费用类别须为映射')
        for key, value in section.items():
            if isinstance(key, str) and (key in ('enabled', 'confirmed', 'draft_allowed') or
                                         key.endswith(('_enabled', '_confirmed'))):
                if not isinstance(value, bool):
                    raise RuntimeError('店铺全周期开关须使用 YAML 布尔值 true 或 false')

    
    def _env_override(section: str, key: str, env_var: str) -> None:
        """env_var 设了就覆盖 config[section][key]. yaml merge 后用,确保 env 最高优."""
        v = os.getenv(env_var)
        if v:
            config.setdefault(section, {})[key] = v

    def _env_bool_override(section: str, key: str, env_var: str) -> None:
        """布尔环境变量强覆盖;值不合法时拒绝启动,避免试验开关误开。"""
        raw = (os.getenv(env_var) or '').strip().lower()
        if not raw:
            return
        truthy = {'1', 'true', 'yes', 'on'}
        falsy = {'0', 'false', 'no', 'off'}
        if raw not in truthy | falsy:
            raise RuntimeError(
                f"{env_var}={raw!r} 不是布尔值:"
                "请使用 true/false、1/0、yes/no 或 on/off"
            )
        config.setdefault(section, {})[key] = raw in truthy

    def _parse_port(env_var: str):
        """读一个端口号环境变量。没设返回 None;设了但不合法就**明确报错**。

        为什么不静默回落到 yaml 的值:那会让人以为自己的覆盖生效了,实际连的还是老地方,
        而且排查时毫无线索(URL 里是对的端口,行为却不对)。宁可起不来。
        这与本文件对 JWT_SECRET_KEY / DB 密码占位串的处理方式一致。

        原实现是裸 `int(os.getenv(...))`:填错一个字母就在 import 期抛 ValueError,
        报错里既没有变量名也没有值,看不出是配置问题。
        """
        raw = (os.getenv(env_var) or '').strip()
        if not raw:
            return None
        try:
            port = int(raw)
        except ValueError:
            raise RuntimeError(
                f"{env_var}={raw!r} 不是整数:端口必须是 1-65535 的数字"
            ) from None
        if not 1 <= port <= 65535:
            raise RuntimeError(f"{env_var}={port} 超出范围:端口必须在 1-65535")
        return port

    
    _env_override('auth', 'jwt_secret_key', 'JWT_SECRET_KEY')

    
    _env_override('database', 'password', 'DB_PASSWORD')
    _env_override('business_db', 'password', 'BUSINESS_DB_PASSWORD')
    _env_override('lingxing_db', 'password', 'LINGXING_DB_PASSWORD')
    _env_override('lingxing_openapi', 'app_id', 'LINGXING_APP_ID')
    _env_override('lingxing_openapi', 'app_secret', 'LINGXING_APP_SECRET')
    _env_override('image_search', 'upstream_url', 'IMAGE_SEARCH_UPSTREAM_URL')
    
    _env_bool_override('prompt_gen', 'vnext_enabled', 'PROMPT_GEN_VNEXT_ENABLED')
    _env_override(
        'prompt_gen',
        'vnext_upstream_url',
        'PROMPT_GEN_VNEXT_UPSTREAM_URL',
    )
    
    
    _env_override('clearance_bi', 'source_dir', 'CLEARANCE_BI_SOURCE_DIR')
    _env_override('fba_tax_upload', 'mount_root', 'FBA_TAX_UPLOAD_MOUNT_ROOT')

    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    
    _env_override('board_db', 'host', 'BOARD_DB_HOST')
    _board_db_port = _parse_port('BOARD_DB_PORT')
    if _board_db_port is not None:
        config.setdefault('board_db', {})['port'] = _board_db_port

    
    _env_override('feishu', 'app_secret', 'FEISHU_APP_SECRET')

    
    _env_override('procurement_clearance', 'portal_base_url', 'CLEARANCE_PORTAL_BASE_URL')
    _env_override('feishu_clearance', 'app_id', 'FEISHU_CLEARANCE_APP_ID')
    _env_override('feishu_clearance', 'app_secret', 'FEISHU_CLEARANCE_APP_SECRET')

    
    _env_override('market_cycle', 'root', 'MARKET_CYCLE_ROOT')
    _env_override('feishu_ops', 'app_id', 'FEISHU_APP_ID_OPS')
    _env_override('feishu_ops', 'app_secret', 'FEISHU_APP_SECRET_OPS')

    
    
    _env_override('feishu_yyzj', 'app_id', 'FEISHU_APP_ID_YYZJ')
    _env_override('feishu_yyzj', 'app_secret', 'FEISHU_APP_SECRET_YYZJ')

    
    
    
    
    
    
    _env_override('feishu_fba', 'app_id', 'FEISHU_APP_ID_FBA')
    _env_override('feishu_fba', 'app_secret', 'FEISHU_APP_SECRET_FBA')
    _env_override('feishu_fba', 'bot_open_id', 'FEISHU_BOT_OPEN_ID_FBA')

    
    
    _env_override('feishu_it', 'app_id', 'FEISHU_APP_ID_IT')
    _env_override('feishu_it', 'app_secret', 'FEISHU_APP_SECRET_IT')

    
    
    _env_override('yingdao', 'access_key_id', 'YINGDAO_ACCESS_KEY_ID')
    _env_override('yingdao', 'access_key_secret', 'YINGDAO_ACCESS_KEY_SECRET')
    _env_override('yingdao', 'notify_webhook', 'YINGDAO_NOTIFY_WEBHOOK')
    _env_override('yingdao', 'trigger_mode', 'YINGDAO_TRIGGER_MODE')
    _env_override('yingdao', 'file_worker_token', 'YINGDAO_FILE_WORKER_TOKEN')
    _env_override('yingdao', 'file_worker_id', 'YINGDAO_FILE_WORKER_ID')
    _yingdao_mode = str(config.setdefault('yingdao', {}).get('trigger_mode') or 'api').strip().lower()
    if _yingdao_mode not in {'api', 'file'}:
        raise RuntimeError('YINGDAO_TRIGGER_MODE 必须为 api 或 file')
    config['yingdao']['trigger_mode'] = _yingdao_mode
    
    external_users_json = os.getenv('YINGDAO_SHIPPING_EXTERNAL_USERS_JSON')
    if external_users_json:
        try:
            external_users = json.loads(external_users_json)
        except (ValueError, TypeError) as exc:
            raise RuntimeError('YINGDAO_SHIPPING_EXTERNAL_USERS_JSON 必须是 JSON 数组') from exc
        if not isinstance(external_users, list):
            raise RuntimeError('YINGDAO_SHIPPING_EXTERNAL_USERS_JSON 必须是 JSON 数组')
        config.setdefault('yingdao', {}).setdefault('shipping_order', {})['external_users'] = external_users

    
    
    _listing = config.setdefault('listing', {})

    def _listing_env_inject(section: str, key: str, env_var: str) -> None:
        """把 LISTING_*  env 注入到 config['listing'][section][key] (nested dict)."""
        v = os.getenv(env_var)
        if v:
            _listing.setdefault(section, {})[key] = v

    _listing_env_inject('feishu',     'app_secret',           'LISTING_FEISHU_APP_SECRET')
    _listing_env_inject('sp_api',     'client_id',            'LISTING_SP_API_CLIENT_ID')
    _listing_env_inject('sp_api',     'client_secret',        'LISTING_SP_API_CLIENT_SECRET')
    _listing_env_inject('sp_api',     'aws_access_key_id',    'LISTING_AWS_ACCESS_KEY_ID')
    _listing_env_inject('sp_api',     'aws_secret_access_key','LISTING_AWS_SECRET_ACCESS_KEY')
    _listing_env_inject('superbed',   'token',                'LISTING_SUPERBED_TOKEN')
    _listing_env_inject('competitor', 'api_key',              'LISTING_RAPIDAPI_KEY')
    _listing_env_inject('minimax',    'api_key',              'LISTING_MINIMAX_API_KEY')
    _listing_env_inject('gemini',     'api_key',              'LISTING_GEMINI_API_KEY')
    
    
    _listing_env_inject('s3',         'bucket',               'LISTING_S3_BUCKET')
    _listing_env_inject('s3',         'region',               'LISTING_S3_REGION')
    _listing_env_inject('s3',         'access_key',           'LISTING_S3_ACCESS_KEY')
    _listing_env_inject('s3',         'secret_key',           'LISTING_S3_SECRET_KEY')
    _listing_env_inject('s3',         'prefix',               'LISTING_S3_PREFIX')
    _listing_env_inject('database',   'host',                 'LISTING_DB_HOST')
    _listing_env_inject('database',   'username',             'LISTING_DB_USER')
    _listing_env_inject('database',   'password',             'LISTING_DB_PASSWORD')
    _listing_env_inject('database',   'database',             'LISTING_DB_NAME')
    
    
    listing_db_port = _parse_port('LISTING_DB_PORT')
    if listing_db_port is not None:
        _listing.setdefault('database', {})['port'] = listing_db_port

    
    jwt_key = config.get('auth', {}).get('jwt_secret_key')
    if not jwt_key or str(jwt_key).startswith('REPLACE_ME'):
        raise RuntimeError(
            "JWT_SECRET_KEY 必须显式配置:\n"
            "  - 设置环境变量 JWT_SECRET_KEY=<long-random-string>, 或\n"
            "  - 在 config.yaml 加 auth.jwt_secret_key: <long-random-string>\n"
            "推荐生成方式: openssl rand -base64 32\n"
            "原代码兜底 'your-secret-key-change-in-production' 已删 — 该值泄漏后可伪造任意 token."
        )

    
    cors_origins = (config.get('cors') or {}).get('allowed_origins') or []
    if not isinstance(cors_origins, list) or not cors_origins:
        raise RuntimeError(
            "cors.allowed_origins 必须在 config.yaml 配置为非空列表:\n"
            '  cors:\n'
            '    allowed_origins:\n'
            '      - "http://localhost:5173"\n'
            '      - "http://<内网部署 IP>:<port>"\n'
            "原 allow_origins=['*'] + allow_credentials=True 违反 RFC 6454, 不再兜底."
        )

    
    
    for _section, _env_var in [
        ('database', 'DB_PASSWORD'),
        ('business_db', 'BUSINESS_DB_PASSWORD'),
        ('lingxing_db', 'LINGXING_DB_PASSWORD'),
    ]:
        _pw = (config.get(_section) or {}).get('password', '')
        if isinstance(_pw, str) and _pw.startswith('REPLACE_ME'):
            raise RuntimeError(
                f"{_section}.password 是占位串 'REPLACE_ME_*'. "
                f"请在 backend/.env 设 {_env_var}=<真实密码> "
                f"(参考 backend/.env.example)."
            )

    return config


config = load_config()
