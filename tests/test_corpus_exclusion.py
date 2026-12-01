"""CORPUS_EXCLUDE drops a publication from the index.

It exists for the public deployment. Running locally is reading documents you hold; serving
retrieved text from a public URL is distribution, and SSAE 18 is AICPA copyright. These tests
pin the three things that have to move together, because two of them fail silently.
"""

import importlib
import os
import pathlib
import re

import pytest

import agents.config
import agents.controls_framework_expert as expert
import agents.corpus

PDFS_PRESENT = all((agents.config.FRAMEWORKS_DIR / s.filename).exists()
                   for s in agents.corpus.SOURCES)


def reload_with(exclude: str | None):
    if exclude is None:
        os.environ.pop("CORPUS_EXCLUDE", None)
    else:
        os.environ["CORPUS_EXCLUDE"] = exclude
    importlib.reload(agents.config)
    importlib.reload(agents.corpus)
    importlib.reload(expert)


@pytest.fixture(autouse=True)
def restore_env():
    before = os.environ.get("CORPUS_EXCLUDE")
    yield
    reload_with(before)


def test_nothing_excluded_by_default():
    reload_with(None)
    assert "SSAE No. 18" in agents.corpus.corpus_frameworks()


@pytest.mark.skipif(not PDFS_PRESENT,
                    reason="source PDFs absent; run data/fetch_frameworks.py (see DATA.md)")
def test_an_excluded_publication_contributes_no_chunks():
    reload_with("SSAE No. 18")
    assert "SSAE No. 18" not in agents.corpus.corpus_frameworks()
    frameworks = {d.metadata["framework"] for d in agents.corpus.load_corpus()}
    assert "SSAE No. 18" not in frameworks
    assert "NIST SP 800-53 Rev. 5" in frameworks, "exclusion took the rest of the corpus with it"


def test_the_store_directory_changes_with_the_exclusion():
    """The store is only built when its directory is empty. Reusing one name across
    different corpora would silently serve an index that still held the excluded text."""
    reload_with(None)
    default = agents.config.VECTORSTORE_DIR
    reload_with("SSAE No. 18")
    assert agents.config.VECTORSTORE_DIR != default


def test_an_excluded_publication_is_not_searched():
    reload_with("SSAE No. 18")
    searched = {p for publications, _, _ in expert.retrieval_groups() for p in publications}
    assert "SSAE No. 18" not in searched


def test_the_retrieval_budget_survives_losing_a_whole_group():
    """SSAE 18 is the only publication in the standards group. Without redistribution its
    budget would be unspendable and every answer would drop from 7 passages to 4."""
    reload_with(None)
    before = sum(b for _, b, _ in expert.retrieval_groups())
    reload_with("SSAE No. 18")
    assert sum(b for _, b, _ in expert.retrieval_groups()) == before


def test_the_prompt_is_told_what_is_held():
    """The expert may only speak to absence because it is given the list. Without this the
    'do not claim a framework is absent' rule would gag it on genuine exclusions."""
    src = pathlib.Path("agents/controls_framework_expert.py").read_text()
    assert '"held": ", ".join(corpus_frameworks())' in src
    assert "{held}" in src


def test_the_dockerfile_sets_the_exclusion_before_building_the_store():
    """The ordering trap. ENV after the build step ships an index containing SSAE 18 and then
    rebuilds a second one inside the container on the first request."""
    text = pathlib.Path("Dockerfile").read_text()
    env_at = text.index("ENV CORPUS_EXCLUDE")
    build_at = text.index("get_vectorstore()")
    assert env_at < build_at, "CORPUS_EXCLUDE must be set before the vector store is built"
    assert re.search(r'ENV CORPUS_EXCLUDE="SSAE No\. 18"', text)
