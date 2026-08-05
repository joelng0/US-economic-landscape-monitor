"""Config loading for the stage-3 interpreters, independent of stage 2.

Exists so the interpreter package never imports `news.run` just to read
`taxonomy.yaml`. That import pulled the whole retrieval stack (bigquery,
yfinance, fredapi, spacy) into the PAID stage-3 process -- including a BigQuery
client that looks for Application Default Credentials, which stage 3 has no
business holding. Same "reimplemented, not imported" precedent as
`interpret.py`'s local `_safe_call`; `news/sources/gdelt.py` already keeps its
own copy of this loader for the same reason.

Stage 3 reads ONE config file and needs `pyyaml` to do it.
"""

from pathlib import Path

import yaml

from news.interpreters.paths import TAXONOMY_PATH


def load_taxonomy(path: Path = TAXONOMY_PATH) -> dict:
    """The taxonomy dict (bucket -> {specialist_brief, gkg_themes, ...}). Only
    `specialist_brief` is read by the interpreters."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)
