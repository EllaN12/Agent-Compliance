# *** CORPUS LOADER ***
#
# The framework corpus is now the real source documents, not paraphrased markdown. Each
# publication has its own internal structure, and a generic character splitter would
# destroy the property that makes this RAG useful: ONE CHUNK PER CONTROL, so an answer can
# cite "NIST 800-53 AC-6" and the reader can go look it up.
#
# So each source gets a heading pattern, and chunks are cut at those headings:
#
#   NIST SP 800-53r5    AC-6  LEAST PRIVILEGE              -> one chunk per control
#   AI RMF Playbook     GOVERN 1.1                         -> one chunk per subcategory
#   NIST CSF 2.0        GV.OC-01: ...                      -> one chunk per outcome
#   SSAE No. 18         AT-C Section 205                   -> one chunk per AT-C section
#
# Two corpora, not one (the distinction the architecture was missing):
#   corpus="framework"  what the BANK is assessed against  -> 800-53, AI RMF, CSF 2.0, ISO
#   corpus="standard"   how third-party assurance WORKS    -> SSAE 18
#
# The SOC 2 Trust Services Criteria are deliberately NOT in the index. The criteria text
# is AICPA copyright and cannot be redistributed, and a paraphrase cannot support the
# property this corpus exists for - a citation the reader can go and verify. SOC 2
# criteria still appear as cross-framework MAPPINGS on findings and validator results;
# mapping to a criterion does not require holding its text.
#
# A vendor's SOC 2 report is neither framework nor standard. It is evidence, and
# evidence lives in data/evidence/.
#
# CORPUS_EXCLUDE drops publications from the index by framework name, comma-separated. It
# exists for the public deployment: running locally is reading documents you hold, but
# serving retrieved text from a public URL is distribution, and SSAE 18 is AICPA copyright.
# The deployed image sets CORPUS_EXCLUDE="SSAE No. 18" (see Dockerfile); the local corpus is
# unchanged, so vendor-reliance questions still have grounding when you work on them.
#
# This does not weaken the vendor SOC 2 assessment itself. That verdict comes from
# check_vendor_soc2_report in control_validator.py - a deterministic check over an evidence
# file - not from retrieved standard text. What is lost is the ability to answer "what does
# AT-C 305 require" from the source, which the expert will now say it cannot do.

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from .config import FRAMEWORKS_DIR

# The embedder (Chroma's default all-MiniLM-L6-v2) silently TRUNCATES anything past 256
# word pieces. Chunks must therefore fit inside that window or the tail is indexed as if it
# did not exist. 256 word pieces is roughly 1,024 characters of English prose; the budget
# below leaves room for the "[framework] CONTROL-ID - Title" header prepended to every
# chunk, which is what keeps a sub-chunk citable.
EMBED_WINDOW_CHARS = 1024
HEADER_BUDGET = 120
MAX_CHARS = EMBED_WINDOW_CHARS - HEADER_BUDGET      # ~904 chars of body per chunk
CHUNK_OVERLAP = 120
MIN_CHARS = 120           # drop table-of-contents slivers
MIN_CHARS_BY_SOURCE = {"NIST.CSWP.29.pdf": 40}  # CSF outcomes are one or two sentences


@dataclass(frozen=True)
class Source:
    filename: str
    framework: str
    corpus: str                 # "framework" | "standard"
    pattern: str                # heading regex, MULTILINE; group(1) = id, group(2) = title
    requires_near: tuple = ()    # heading is real only if one of these follows it


SOURCES: list[Source] = [
    Source(
        "NIST.SP.800-53r5.pdf", "NIST SP 800-53 Rev. 5", "framework",
        r"^[ \t]*([A-Z]{2}-\d+(?:\(\d+\))?)[ \t]{2,}([A-Z][A-Z0-9 &,/()\-']{4,})[ \t]*$",
        # The control id also appears in the table of contents and in page headers; a real
        # catalog entry is followed by the Control:/Discussion: structure.
        requires_near=("Control:", "Discussion:", "Control Enhancements:"),
    ),
    Source(
        "AI_RMF_Playbook.pdf", "NIST AI RMF Playbook", "framework",
        r"^[ \t]*((?:GOVERN|MAP|MEASURE|MANAGE)[ \t]\d+\.\d+)[ \t]*$",
    ),
    Source(
        "NIST.CSWP.29.pdf", "NIST CSF 2.0", "framework",
        # CSF 2.0 lists its outcomes as bullets: "o GV.OC-01: The organizational mission..."
        r"^[ \t]*o?[ \t]*((?:GV|ID|PR|DE|RS|RC)\.[A-Z]{2}-\d{2})[ \t]*:[ \t]*(.*)$",
    ),
    Source(
        "ssae-18.pdf", "SSAE No. 18", "standard",
        r"^[ \t]*(AT-C [Ss]ection \d+)[ \t]*\*?[ \t]*$",
    ),
]

# ISO 27001 Annex A is not redistributable, so no PDF exists for it here; the paraphrased
# markdown is its stand-in and is labelled as such in the file itself.
MARKDOWN_SOURCES = {
    "iso_27001_annex_a.md": ("ISO/IEC 27001 Annex A", "framework"),
}


def _pdf_to_text(path: Path) -> str:
    if not shutil.which("pdftotext"):
        raise RuntimeError(
            "pdftotext is required to load the framework PDFs. Install poppler-utils "
            "(apt-get install -y poppler-utils; brew install poppler)."
        )
    # Fixed executable, argument list (no shell); pdftotext is located on PATH above.
    out = subprocess.run(["pdftotext", "-layout", str(path), "-"],  # noqa: S603, S607
                         capture_output=True, check=True)
    return out.stdout.decode("utf-8", errors="replace")


def _cut_at_headings(text: str, src: Source) -> list[tuple[str, str, str]]:
    """-> [(control_id, title, body)] cut at each heading match."""
    matches = [m for m in re.finditer(src.pattern, text, flags=re.MULTILINE)]
    if src.requires_near:
        kept = []
        for m in matches:
            window = text[m.end(): m.end() + 2500]
            if any(marker in window for marker in src.requires_near):
                kept.append(m)
        matches = kept

    sections: list[tuple[str, str, str]] = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        control_id = re.sub(r"\s+", " ", m.group(1)).strip()
        title = ""
        if m.re.groups >= 2 and m.group(2):
            title = re.sub(r"\s+", " ", m.group(2)).strip()
            if title.isupper():
                title = title.title()
        body = text[m.end(): end].strip()
        sections.append((control_id, title, body))

    # The same control id can appear more than once (front matter, appendices). Keep the
    # longest body per id - that is the catalog entry rather than a cross-reference.
    best: dict[str, tuple[str, str, str]] = {}
    for cid, title, body in sections:
        if cid not in best or len(body) > len(best[cid][2]):
            best[cid] = (cid, title, body)
    return list(best.values())


def _documents_for(src: Source, directory: Path) -> list[Document]:
    path = directory / src.filename
    if not path.exists():
        return []
    text = _pdf_to_text(path)
    splitter = RecursiveCharacterTextSplitter(chunk_size=MAX_CHARS, chunk_overlap=CHUNK_OVERLAP)
    docs: list[Document] = []
    for control_id, title, body in _cut_at_headings(text, src):
        if len(title) + len(body) < MIN_CHARS_BY_SOURCE.get(src.filename, MIN_CHARS):
            continue
        header = f"{control_id}" + (f" - {title}" if title else "")
        meta = {"source": src.filename, "framework": src.framework,
                "corpus": src.corpus, "control": control_id, "title": title}
        pieces = splitter.split_text(body) if len(body) > MAX_CHARS else [body]
        for n, piece in enumerate(pieces):
            docs.append(Document(
                page_content=f"[{src.framework}] {header}\n\n{piece}",
                metadata={**meta, "part": n} if len(pieces) > 1 else meta,
            ))
    return docs


def _markdown_documents(directory: Path) -> list[Document]:
    splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=[("#", "framework_heading"), ("##", "control_heading")])
    sub = RecursiveCharacterTextSplitter(chunk_size=MAX_CHARS, chunk_overlap=CHUNK_OVERLAP)
    docs: list[Document] = []
    for name, (framework, corpus) in MARKDOWN_SOURCES.items():
        path = directory / name
        if not path.exists():
            continue
        for chunk in splitter.split_text(path.read_text()):
            heading = chunk.metadata.get("control_heading", "")
            control = heading.split(" - ")[0].strip() if heading else ""
            meta = {"source": name, "framework": framework, "corpus": corpus,
                    "control": control, "title": heading}
            body = chunk.page_content
            pieces = sub.split_text(body) if len(body) > MAX_CHARS else [body]
            for n, piece in enumerate(pieces):
                docs.append(Document(
                    page_content=f"[{framework}] {heading}\n\n{piece}".strip(),
                    metadata={**meta, "part": n} if len(pieces) > 1 else meta,
                ))
    return docs


def excluded_frameworks() -> frozenset[str]:
    """Framework names dropped from the index, from CORPUS_EXCLUDE."""
    raw = os.environ.get("CORPUS_EXCLUDE", "")
    return frozenset(n.strip() for n in raw.split(",") if n.strip())


def corpus_frameworks() -> list[str]:
    """Publications this corpus will actually hold, in SOURCES order then markdown."""
    excluded = excluded_frameworks()
    names = [s.framework for s in SOURCES] + [fw for fw, _ in MARKDOWN_SOURCES.values()]
    return [n for n in names if n not in excluded]


def load_corpus(directory: Path = FRAMEWORKS_DIR) -> list[Document]:
    """Every chunk carries framework, control id and corpus ('framework' | 'standard')."""
    excluded = excluded_frameworks()
    docs: list[Document] = []
    for src in SOURCES:
        if src.framework in excluded:
            continue
        docs.extend(_documents_for(src, directory))
    docs.extend(d for d in _markdown_documents(directory)
                if d.metadata["framework"] not in excluded)
    return docs


def truncation_report(docs: list[Document]) -> str:
    """How much of the corpus the embedder actually sees. Should be ~100%."""
    total = sum(len(d.page_content) for d in docs)
    seen = sum(min(len(d.page_content), EMBED_WINDOW_CHARS) for d in docs)
    over = sum(1 for d in docs if len(d.page_content) > EMBED_WINDOW_CHARS)
    return (f"chunks over the embed window: {over} of {len(docs)} "
            f"({over/len(docs)*100:.1f}%)\n"
            f"characters embedded:          {seen:,} of {total:,} "
            f"({seen/total*100:.1f}%)")


def corpus_summary(docs: list[Document]) -> str:
    rows: dict[tuple[str, str], list[int]] = {}
    for d in docs:
        key = (d.metadata["corpus"], d.metadata["framework"])
        rows.setdefault(key, []).append(len(d.page_content))
    lines = [f"{'corpus':10s} {'framework':30s} {'chunks':>7s} {'avg chars':>10s}"]
    for (corpus, fw), sizes in sorted(rows.items()):
        lines.append(f"{corpus:10s} {fw:30s} {len(sizes):7d} {sum(sizes)//len(sizes):10d}")
    lines.append(f"{'':10s} {'TOTAL':30s} {len(docs):7d}")
    return "\n".join(lines)


if __name__ == "__main__":
    corpus = load_corpus()
    print(corpus_summary(corpus))
    print()
    print(truncation_report(corpus))
