"""Source documents for the framework corpus.

The corpus is built from published standards. Those PDFs are NOT committed to this
repository:

  * The NIST publications are US Government works in the public domain, but they are
    ~10 MB and are better fetched than vendored.
  * SSAE No. 18 is an AICPA publication and is copyrighted. It may be used locally; it
    may not be redistributed here.

Run this to see what is present and where to get what is missing:

    python data/fetch_frameworks.py            # report status
    python data/fetch_frameworks.py --verify   # also check SHA-256 against the recorded digest

Drop each PDF into data/frameworks/ under the exact filename below, then build the
vector store (agents/corpus.py reads these filenames directly).
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path

FRAMEWORKS_DIR = Path(__file__).resolve().parent / "frameworks"


@dataclass(frozen=True)
class SourceDoc:
    filename: str
    title: str
    publisher: str
    landing_page: str       # stable landing page, not a direct PDF link (those move)
    license: str
    redistributable: bool
    sha256: str             # digest of the copy this corpus was built and tested against


SOURCES: list[SourceDoc] = [
    SourceDoc(
        "NIST.SP.800-53r5.pdf",
        "SP 800-53 Rev. 5 — Security and Privacy Controls for Information Systems",
        "NIST",
        "https://csrc.nist.gov/pubs/sp/800/53/r5/upd1/final",
        "US Government work — public domain",
        True,
        "fc63bcd61715d0181dd8e85998b1e6201ae3515fc6626102101cab1841e11ec6",
    ),
    SourceDoc(
        "NIST.CSWP.29.pdf",
        "The NIST Cybersecurity Framework (CSF) 2.0",
        "NIST",
        "https://www.nist.gov/cyberframework",
        "US Government work — public domain",
        True,
        "3c31f46fee98cac0c4323453e5109291a213b4de7fef8c058af9bf67f717433c",
    ),
    SourceDoc(
        "AI_RMF_Playbook.pdf",
        "AI Risk Management Framework Playbook",
        "NIST",
        "https://airc.nist.gov/AI_RMF_Knowledge_Base/Playbook",
        "US Government work — public domain",
        True,
        "65d6101d806502875aadb0fd19a75c3a9cc9a5e9461129e9398a39192d8202d2",
    ),
    SourceDoc(
        "ssae-18.pdf",
        "SSAE No. 18 — Attestation Standards: Clarification and Recodification",
        "AICPA",
        "https://www.aicpa-cima.com/resources/download/ssae-no-18",
        "Copyright AICPA — local use only, NOT redistributable",
        False,
        "a9e3076e783a8b3a4f826953dfc77b28d1c938bf461a214f5b00daa3eaba8011",
    ),
]


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--verify", action="store_true", help="check SHA-256 of present files")
    args = ap.parse_args()

    FRAMEWORKS_DIR.mkdir(parents=True, exist_ok=True)
    missing, mismatched = [], []

    for src in SOURCES:
        path = FRAMEWORKS_DIR / src.filename
        if not path.exists():
            missing.append(src)
            print(f"MISSING  {src.filename}")
            continue
        if args.verify:
            actual = digest(path)
            if actual != src.sha256:
                mismatched.append(src)
                print(f"DIGEST   {src.filename}  (differs from the tested copy — a newer revision?)")
                continue
        print(f"present  {src.filename}")

    if missing:
        print("\nDownload the missing documents from their publisher:\n")
        for src in missing:
            print(f"  {src.filename}")
            print(f"    {src.title}")
            print(f"    {src.publisher} — {src.license}")
            print(f"    {src.landing_page}\n")

    if mismatched:
        print("\nA differing digest is not necessarily an error — publishers issue updates. The\n"
              "corpus tests pin chunk counts, so re-run tests/test_corpus_and_retrieval.py after\n"
              "replacing a document.\n")

    ready = not missing
    print(f"\n{'Corpus sources complete.' if ready else 'Corpus sources incomplete.'} "
          f"{len(SOURCES) - len(missing)}/{len(SOURCES)} present.")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(main())
