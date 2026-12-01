# Shared configuration: paths and the LLM factory (first-party Claude API).

import hashlib
import os
from pathlib import Path

from ._claude_aws import DEFAULT_EFFORT, MODEL, ChatClaudeAWS, make_llm  # noqa: F401

PACKAGE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PACKAGE_DIR / "data"
FRAMEWORKS_DIR = DATA_DIR / "frameworks"
EVIDENCE_DIR = DATA_DIR / "evidence"
FINDINGS_DB_PATH = DATA_DIR / "compliance_findings.db"
# Versioned: the chunking strategy changed (sized to the embedder window), so an old store
# must not be reused silently. Bump this whenever agents/corpus.py changes shape.
#
# The suffix carries CORPUS_EXCLUDE as well, because a store built with a publication
# excluded is a different store. Without it, switching the variable would silently reuse an
# index that still held the excluded text - the store is only built when the directory is
# empty, so nothing would rebuild and nothing would complain.
def _vectorstore_dir() -> Path:
    exclude = os.environ.get("CORPUS_EXCLUDE", "").strip()
    if not exclude:
        return DATA_DIR / "frameworks_chroma_v2.db"
    tag = hashlib.sha256(",".join(sorted(
        n.strip() for n in exclude.split(",") if n.strip())).encode()).hexdigest()[:8]
    return DATA_DIR / f"frameworks_chroma_v2_{tag}.db"


VECTORSTORE_DIR = _vectorstore_dir()
CHECKPOINT_DB_PATH = DATA_DIR / "checkpoints.db"

# Optional local override: a credentials.yml one level above the repository root,
# kept outside version control.
CREDENTIALS_PATH = PACKAGE_DIR.parent.parent / "credentials.yml"


def get_llm(effort: str | None = None, model: str = MODEL):
    return make_llm(CREDENTIALS_PATH, effort=effort, model=model)
