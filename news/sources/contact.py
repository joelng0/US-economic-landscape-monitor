"""The User-Agent header every outbound fetch sends.

The contact address is personal, so it lives in `.env` as CONTACT_EMAIL, not in
the code. `dotenv_values` reads the file WITHOUT exporting anything into
os.environ, so no other secret in `.env` enters the process.
"""

from pathlib import Path

from dotenv import dotenv_values

_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
_contact = (dotenv_values(_ENV_PATH).get("CONTACT_EMAIL") or "").strip()

USER_AGENT = f"NewsPipeline/1.0 ({_contact})" if _contact else "NewsPipeline/1.0"
HEADERS = {"User-Agent": USER_AGENT}