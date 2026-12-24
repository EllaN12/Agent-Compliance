"""CORPUS_EXCLUDE drops a publication from the index.

Nothing sets it by default, so the deployed image and a local run hold the same corpus. These
tests pin the things that have to move together when it is used, because they fail silently.
"""

import importlib
import os
import pathlib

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
    assert "SSAE 18 Summary" in agents.corpus.corpus_frameworks()


@pytest.mark.skipif(not PDFS_PRESENT,
                    reason="source PDFs absent; run data/fetch_frameworks.py (see DATA.md)")
def test_an_excluded_publication_contributes_no_chunks():
    reload_with("SSAE 18 Summary")
    assert "SSAE 18 Summary" not in agents.corpus.corpus_frameworks()
    frameworks = {d.metadata["framework"] for d in agents.corpus.load_corpus()}
    assert "SSAE 18 Summary" not in frameworks
    assert "NIST SP 800-53 Rev. 5" in frameworks, "exclusion took the rest of the corpus with it"


def test_the_store_directory_changes_with_the_exclusion():
    """The store is only built when its directory is empty. Reusing one name across
    different corpora would silently serve an index that still held the excluded text."""
    reload_with(None)
    default = agents.config.VECTORSTORE_DIR
    reload_with("SSAE 18 Summary")
    assert agents.config.VECTORSTORE_DIR != default


def test_an_excluded_publication_is_not_searched():
    reload_with("SSAE 18 Summary")
    searched = {p for publications, _, _ in expert.retrieval_groups() for p in publications}
    assert "SSAE 18 Summary" not in searched


def test_the_retrieval_budget_survives_losing_a_whole_group():
    """The SSAE 18 summary is the only publication in the standards group. Without redistribution its
    budget would be unspendable and every answer would drop from 7 passages to 4."""
    reload_with(None)
    before = sum(b for _, b, _ in expert.retrieval_groups())
    reload_with("SSAE 18 Summary")
    assert sum(b for _, b, _ in expert.retrieval_groups()) == before


def test_the_prompt_is_told_what_is_held():
    """The expert may only speak to absence because it is given the list. Without this the
    'do not claim a framework is absent' rule would gag it on genuine exclusions."""
    src = pathlib.Path("agents/controls_framework_expert.py").read_text()
    assert '"held": ", ".join(corpus_frameworks())' in src
    assert "{held}" in src


def test_the_deployed_image_holds_the_same_corpus_as_a_local_run():
    """No exclusion in the image, and the AICPA's PDF never copied into it."""
    assert "CORPUS_EXCLUDE" not in pathlib.Path("Dockerfile").read_text()
    for ignore in (".dockerignore", ".gcloudignore"):
        assert "data/frameworks/ssae-18.pdf" in pathlib.Path(ignore).read_text().splitlines()
