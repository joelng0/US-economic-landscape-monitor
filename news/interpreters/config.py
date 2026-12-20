"""Loads taxonomy.yaml for the interpreters without importing `news.run`, which
would pull the retrieval stack and BigQuery credentials into the paid process.
"""

from pathlib import Path

import yaml

from news.interpreters.paths import TAXONOMY_PATH


def load_taxonomy(path: Path = TAXONOMY_PATH) -> dict:
    """Bucket -> config dict. The interpreters read only `specialist_brief`."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)
