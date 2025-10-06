import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass
class Settings:
    dry_run: bool = os.getenv("DRY_RUN", "true").lower() == "true"
    log_level: str = os.getenv("LOG_LEVEL", "INFO").upper()
    slippage_bps: int = int(os.getenv("SLIPPAGE_BPS", "5"))  # safety cushion


def load_settings() -> Settings:
    return Settings()
