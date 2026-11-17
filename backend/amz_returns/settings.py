"""Runtime credentials stay outside task snapshots."""
from dataclasses import dataclass
from pathlib import Path
import os
from pydantic import SecretStr

@dataclass
class Settings:
    sp_api_client_id: str
    sp_api_client_secret: SecretStr
    minimax_api_key: SecretStr
    minimax_model: str = "MiniMax-M3"
    minimax_base_url: str = "https://api.minimaxi.com/v1"
    minimax_timeout_seconds: int = 180
    data_directory: Path = Path("var/amz_returns")
    portal_url: str = ""

    @classmethod
    def load(cls):
        from config import config
        sp = (config.get("listing") or {}).get("sp_api") or {}
        return cls(
            sp_api_client_id=os.getenv("AMZ_RETURNS_SP_API_CLIENT_ID") or sp.get("client_id", ""),
            sp_api_client_secret=SecretStr(os.getenv("AMZ_RETURNS_SP_API_CLIENT_SECRET") or sp.get("client_secret", "")),
            minimax_api_key=SecretStr(os.getenv("AMZ_RETURNS_MINIMAX_API_KEY") or os.getenv("LISTING_MINIMAX_API_KEY") or ""),
            minimax_model=os.getenv("AMZ_RETURNS_MODEL", "MiniMax-M3"),
            data_directory=Path(os.getenv("AMZ_RETURNS_DATA_DIR", "var/amz_returns")).resolve(),
            portal_url=os.getenv("AMZ_RETURNS_PORTAL_URL", "").rstrip("/"),
        )
