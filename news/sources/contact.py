"""The User-Agent header every outbound fetch sends. The contact address comes
from .env (CONTACT_EMAIL); `dotenv_values` reads it without exporting any other
secret into os.environ.
"""

from pathlib import Path

from dotenv import dotenv_values

_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
_contact = (dotenv_values(_ENV_PATH).get("CONTACT_EMAIL") or "").strip()

USER_AGENT = f"NewsPipeline/1.0 ({_contact})" if _contact else "NewsPipeline/1.0"
HEADERS = {"User-Agent": USER_AGENT}