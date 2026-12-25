"""The corpus and the retrieval rule, without an embedder.

The embedding model itself is not exercised here (it needs a network download). What is
tested is everything that decides WHAT gets embedded and WHICH chunks come back.
"""
import pytest
from langchain_core.documents import Document

from agents.config import FRAMEWORKS_DIR
from agents.controls_framework_expert import (
    K_FRAMEWORK,
    K_STANDARD,
    MAX_PER_FRAMEWORK,
    RETRIEVAL_GROUPS,
    pick,
    retrieve,
)
from agents.corpus import (
    EMBED_WINDOW_CHARS,
    SOURCES,
    load_corpus,
    truncation_report,
)

CORPUS = load_corpus()

# The source PDFs are not committed (DATA.md), so CI does not have them. Tests that assert on
# PDF-derived chunks run wherever the PDFs are present - locally after fetch_frameworks.py,
# and in Cloud Build against the built image - and are skipped where they are not.
PDFS_PRESENT = all((FRAMEWORKS_DIR / s.filename).exists() for s in SOURCES)
requires_pdfs = pytest.mark.skipif(
    not PDFS_PRESENT, reason="source PDFs absent; run data/fetch_frameworks.py (see DATA.md)")


# ------------------------------------------------------------------ what gets embedded

def test_every_chunk_fits_the_embedder_window():
    """all-MiniLM-L6-v2 truncates past 256 word pieces; a chunk past the window is
    indexed as if its tail did not exist."""
    over = [d for d in CORPUS if len(d.page_content) > EMBED_WINDOW_CHARS]
    assert not over, f"{len(over)} chunks would be silently truncated"


@requires_pdfs
def test_all_five_publications_are_present():
    frameworks = {d.metadata["framework"] for d in CORPUS}
    for expected in ("NIST SP 800-53 Rev. 5", "NIST AI RMF Playbook", "NIST CSF 2.0",
                     "SSAE 18 Summary", "ISO/IEC 27001 Annex A"):
        assert expected in frameworks, f"{expected} missing from the corpus"


def test_soc2_criteria_text_is_not_in_the_corpus():
    """The criteria are AICPA copyright and cannot be redistributed, so they are not
    indexed. SOC 2 survives as a cross-framework mapping on findings and validator
    results, which needs no criteria text."""
    assert not [d for d in CORPUS if "SOC 2" in d.metadata["framework"]]


@requires_pdfs
def test_the_two_corpora_are_tagged():
    """Frameworks are what the bank is assessed against; standards are how third-party
    assurance works. A vendor's SOC 2 report is neither - it is evidence."""
    assert {d.metadata["corpus"] for d in CORPUS} == {"framework", "standard"}
    standards = {d.metadata["framework"] for d in CORPUS
                 if d.metadata["corpus"] == "standard"}
    assert standards == {"SSAE 18 Summary"}


@requires_pdfs
def test_chunks_carry_a_citable_control_id():
    catalog = [d for d in CORPUS if d.metadata["framework"] == "NIST SP 800-53 Rev. 5"]
    assert all(d.metadata["control"] for d in catalog)
    controls = {d.metadata["control"] for d in catalog}
    for known in ("AC-6", "AU-2", "SC-8", "CM-6"):
        assert known in controls, f"{known} not indexed"


def test_the_ssae18_summary_is_indexed_by_section():
    """105 and 205 are the two a SOC 2 examination is performed under; 320 is SOC 1 and
    defines type 1 / type 2, carve-outs and complementary controls."""
    ids = {d.metadata["control"] for d in CORPUS
           if d.metadata["framework"] == "SSAE 18 Summary"}
    assert {"AT-C Section 105", "AT-C Section 205", "AT-C Section 320"} <= ids


def test_the_aicpa_text_is_never_indexed():
    """SSAE 18 is AICPA copyright. Only our own summary may be indexed, locally as well as in
    the deployed image, so the two give the same answers."""
    assert not [s for s in SOURCES if "ssae" in s.filename.lower()]
    ssae = {d.metadata["source"] for d in CORPUS if "SSAE" in d.metadata["framework"]}
    assert ssae == {"ssae_18_summary.md"}


@requires_pdfs
def test_ai_rmf_and_csf_subcategories_are_indexed():
    rmf = {d.metadata["control"] for d in CORPUS
           if d.metadata["framework"] == "NIST AI RMF Playbook"}
    assert "GOVERN 1.1" in rmf and any(c.startswith("MEASURE") for c in rmf)
    csf = {d.metadata["control"] for d in CORPUS
           if d.metadata["framework"] == "NIST CSF 2.0"}
    assert "GV.OC-01" in csf


def test_truncation_report_is_clean():
    assert "(0.0%)" in truncation_report(CORPUS)
    assert "(100.0%)" in truncation_report(CORPUS)


# ------------------------------------------------------------------ what comes back

def _doc(fw):
    return Document(page_content="x", metadata={"framework": fw, "corpus": "framework"})


def _scored(fw, distance):
    """A (document, distance) pair, the shape Chroma returns. Smaller is nearer."""
    return (_doc(fw), distance)


class FakeStore:
    """Records what it was asked for. The point of these tests is which searches are issued -
    the real defect was in the candidate pool, not in how candidates were ranked."""

    def __init__(self, by_framework: dict[str, list[float]]):
        self.by_framework = by_framework
        self.calls: list[dict] = []

    def similarity_search_with_score(self, query, k, filter):
        fw = filter["framework"]
        self.calls.append({"k": k, "framework": fw})
        return [_scored(fw, d) for d in self.by_framework.get(fw, [])[:k]]


def test_one_publication_cannot_take_the_whole_budget():
    hits = [_scored("NIST SP 800-53 Rev. 5", 1.0 + i / 10) for i in range(10)]
    assert len(pick(hits, budget=K_FRAMEWORK)) == MAX_PER_FRAMEWORK


def test_pick_ranks_by_distance_not_by_arrival_order():
    """Candidates now arrive grouped by publication, so the merge has to sort them."""
    hits = [_scored("NIST CSF 2.0", 1.9), _scored("ISO/IEC 27001 Annex A", 1.2),
            _scored("NIST AI RMF Playbook", 1.5)]
    assert [d.metadata["framework"] for d in pick(hits, budget=3)] == [
        "ISO/IEC 27001 Annex A", "NIST AI RMF Playbook", "NIST CSF 2.0"]


def test_fewer_hits_than_budget_is_fine():
    assert len(pick([_scored("NIST CSF 2.0", 1.0)], budget=K_FRAMEWORK)) == 1


# --------------------------------------------------- the candidate pool, which was the bug

def test_every_publication_is_searched_separately():
    """The regression. A single blended search over the framework corpus returned a pool that
    was 16 of 16 NIST SP 800-53 - 89% of that corpus by chunk count - so the AI RMF never
    reached the per-framework cap, because it never reached the candidate list. The expert
    then reported that no AI-governance control was held, with 511 AI RMF chunks in the store.

    The cap was never the fix; giving each publication its own search is.
    """
    store = FakeStore({fw: [1.0] * 4 for group, _, _ in RETRIEVAL_GROUPS for fw in group})
    retrieve(store, "an agent that merges pull requests on its own")
    searched = [c["framework"] for c in store.calls]
    for publications, _, _ in RETRIEVAL_GROUPS:
        for fw in publications:
            assert fw in searched, f"{fw} was never searched and cannot be retrieved"


def test_a_dominant_publication_cannot_crowd_out_the_others():
    """Even when 800-53 is nearer on every candidate, the rest still get into the answer."""
    store = FakeStore({
        "NIST SP 800-53 Rev. 5": [0.1, 0.11, 0.12, 0.13],
        "NIST AI RMF Playbook": [1.4, 1.45, 1.5, 1.55],
        "NIST CSF 2.0": [1.6, 1.65, 1.7, 1.75],
        "ISO/IEC 27001 Annex A": [1.8, 1.85, 1.9, 1.95],
        "SSAE 18 Summary": [1.2, 1.25, 1.3, 1.35],
    })
    got = [d.metadata["framework"] for d in retrieve(store, "q")]
    assert got.count("NIST SP 800-53 Rev. 5") == MAX_PER_FRAMEWORK
    assert "NIST AI RMF Playbook" in got, "AI RMF crowded out again"


def test_a_publication_with_nothing_relevant_drops_out_on_score():
    """Each publication gets a search, not a seat. A quota would put irrelevant control text
    in front of the model on every question."""
    store = FakeStore({
        "NIST SP 800-53 Rev. 5": [0.1, 0.2],
        "NIST AI RMF Playbook": [0.3, 0.4],
        "NIST CSF 2.0": [1.9],
        "ISO/IEC 27001 Annex A": [1.95],
        "SSAE 18 Summary": [0.5],
    })
    got = [d.metadata["framework"] for d in retrieve(store, "q")]
    assert "ISO/IEC 27001 Annex A" not in got


def test_the_standards_budget_is_spendable():
    """The SSAE 18 summary is the only publication in its group, so a per-publication cap there would
    bind against itself and leave part of the budget unusable."""
    store = FakeStore({"SSAE 18 Summary": [1.0, 1.1, 1.2, 1.3]})
    got = [d for d in retrieve(store, "q") if d.metadata["framework"] == "SSAE 18 Summary"]
    assert len(got) == K_STANDARD
