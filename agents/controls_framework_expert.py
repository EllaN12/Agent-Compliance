# *** CONTROLS FRAMEWORK EXPERT (RAG) ***
#
# Retrieval-augmented generation over control text from NIST 800-53, the NIST AI RMF,
# NIST CSF 2.0, ISO 27001 Annex A, and our SSAE 18 summary for how third-party assurance works.
#
# Each "## <CONTROL-ID> - <title>" section becomes one chunk, so retrieval returns
# whole controls and the answer can cite control IDs.

import re
from collections import Counter
from functools import lru_cache
from math import log
from pathlib import Path
from threading import RLock

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_core.messages import BaseMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from pydantic import BaseModel, Field

from .config import VECTORSTORE_DIR
from .corpus import (
    INTERNAL_AGENT_GOVERNANCE,
    SSAE_18_SUMMARY,
    available_frameworks,
    corpus_frameworks,
    load_corpus,
    summary_documents,
)
from .house_style import HOUSE_FORMAT

# Retrieval searches each framework separately and then ranks the results together.
#
# It used to search the two corpora and cap the result at two chunks per framework. The cap
# was the wrong half of the problem. NIST 800-53 is 5,179 of the 5,824 framework chunks, so
# a blended search returned a candidate list that was 16 out of 16 NIST 800-53 - the AI RMF
# never reached the cap, because it never reached the list. Asked which controls govern an
# agent that merges pull requests on its own, the expert returned CA-6 and IR-4 and reported
# that the corpus held no AI-governance control at all, with 511 AI RMF chunks sitting in it.
#
# Giving every framework its own search fixes the pool: each publication puts its best
# passages forward, and they then compete on distance. The cap stays, so one publication
# still cannot take the whole budget, and a framework with nothing relevant to say drops out
# on score rather than being carried by a quota.
FRAMEWORKS = [
    "NIST SP 800-53 Rev. 5",
    "NIST AI RMF Playbook",
    "NIST CSF 2.0",
    "ISO/IEC 27001 Annex A",
    INTERNAL_AGENT_GOVERNANCE,
]
STANDARDS = [SSAE_18_SUMMARY]          # how third-party assurance works, not what we are assessed against
K_FRAMEWORK = 4          # what the bank is assessed against
K_STANDARD = 3           # SSAE 18 summary
MAX_PER_FRAMEWORK = 2    # no single publication may take the whole framework budget
PER_FRAMEWORK_CANDIDATES = 4   # each publication's best few, before they are ranked together

# (publications, budget, cap per publication). The cap exists to stop one publication taking
# a shared budget; the standards group holds a single publication, so a cap there would only
# bind against itself and leave part of the budget unspendable.
RETRIEVAL_GROUPS = (
    (FRAMEWORKS, K_FRAMEWORK, MAX_PER_FRAMEWORK),
    (STANDARDS, K_STANDARD, K_STANDARD),
)


def retrieval_groups() -> tuple:
    """RETRIEVAL_GROUPS narrowed to publications the index actually holds.

    CORPUS_EXCLUDE can remove a publication, and searching for one that is not there costs a query per turn and returns nothing. A group
    left with no publications hands its budget to the first surviving group rather than
    losing it, so excluding a publication does not quietly shrink the context for every
    question: without that, dropping the SSAE 18 summary would take retrieval from 7 passages to 4.
    """
    held = set(corpus_frameworks())
    kept, orphaned_budget = [], 0
    for publications, budget, cap in RETRIEVAL_GROUPS:
        survivors = [p for p in publications if p in held]
        if survivors:
            kept.append([survivors, budget, cap])
        else:
            orphaned_budget += budget
    if kept and orphaned_budget:
        kept[0][1] += orphaned_budget
    return tuple((tuple(p), b, c) for p, b, c in kept)


def pick(scored: list, budget: int, max_per_framework: int = MAX_PER_FRAMEWORK) -> list:
    """Rank (document, distance) pairs together, closest first, capped per framework.

    Chroma returns a distance, so smaller is nearer. Pure and deterministic: no store, no
    model, which is what makes the ordering testable without an API key.
    """
    seen, picked = Counter(), []
    for doc, _ in sorted(scored, key=lambda pair: pair[1]):
        fw = doc.metadata.get("framework", "")
        if seen[fw] >= max_per_framework:
            continue
        seen[fw] += 1
        picked.append(doc)
        if len(picked) >= budget:
            break
    return picked

# Embeddings: Anthropic has no embeddings endpoint, so the store uses Chroma's built-in
# local ONNX MiniLM embedder (embedding_function=None). No extra vendor or API key; the
# ~80 MB model downloads once. Swap in a hosted embedder here if you need higher recall.


# * LOOKUP BY CONTROL ID
#
# "What does RA-5 require?" names its source. Similarity search answers it with whichever two
# RA-5 chunks sit nearest the question, out of 41, so the answer was a fragment and the
# supervisor asked again. A named control is fetched whole instead.

CONTROL_IDS = (
    ("NIST SP 800-53 Rev. 5", re.compile(r"(?<![\w.-])([A-Z]{2})-0?(\d{1,2})(?!\d)"), "{}-{}"),
    ("NIST AI RMF Playbook", re.compile(r"\b(GOVERN|MAP|MEASURE|MANAGE)[ -](\d+\.\d+)"), "{} {}"),
    (INTERNAL_AGENT_GOVERNANCE, re.compile(r"\b(GOVERN|MAP|MEASURE|MANAGE)[ -](\d+\.\d+)"), "{}-{}"),
    ("NIST CSF 2.0", re.compile(r"\b([A-Z]{2}\.[A-Z]{2})-(\d{2})\b"), "{}-{}"),
    ("ISO/IEC 27001 Annex A", re.compile(r"(?<![\w.])(A)\.(\d+\.\d+)"), "{}.{}"),
    (SSAE_18_SUMMARY, re.compile(r"\b(AT-C) (?:SECTION )?(\d{3})\b"), "{} Section {}"),
)
MAX_LOOKUP_CHUNKS = 48       # across all named controls; fits RA-5 (41) and most others whole


def named_controls(text: str) -> list[tuple[str, str]]:
    """(publication, control id) for each control named in the text, in the index's spelling."""
    found = [(m.start(), fw, spelling.format(*m.groups()))
             for fw, pattern, spelling in CONTROL_IDS for m in pattern.finditer(text.upper())]
    return list(dict.fromkeys((fw, control) for _, fw, control in sorted(found)))


def lookup(store, text: str) -> list[Document]:
    """The text of every control named in `text`, in reading order.

    A control too long for its share of the budget gives its passages nearest the question,
    marked as excerpts so the answer does not present them as the whole control.
    """
    held = set(corpus_frameworks())
    matches = []
    for framework, control in named_controls(text):
        where = {"$and": [{"framework": framework}, {"control": control}]}
        if framework in held and (ids := store.get(where=where, include=[])["ids"]):
            matches.append((where, len(ids)))
    docs: list[Document] = []
    for where, total in matches[:MAX_LOOKUP_CHUNKS]:
        share = MAX_LOOKUP_CHUNKS // len(matches) or 1
        if total <= share:
            got = store.get(where=where, include=["documents", "metadatas"])
            found = [Document(page_content=d, metadata=dict(m))
                     for d, m in zip(got["documents"], got["metadatas"], strict=True)]
        else:
            found = [d for d, _ in store.similarity_search_with_score(text, k=share, filter=where)]
        coverage = "complete text" if total <= share else f"excerpt, {share} of {total} passages"
        for d in sorted(found, key=lambda d: d.metadata.get("part", 0)):
            d.metadata["coverage"] = coverage
            docs.append(d)
    return docs


# * ASSURANCE QUESTIONS
#
# Similarity alone ranked the carve-out passage 8th for a question about carve-outs, so the
# expert reported that it held nothing on them. The summary is too long to hand over whole
# (about 12,500 words), so its topics - one per "##" heading - are ranked by meaning and by
# shared words together, and the best are given complete rather than as stray passages.
ASSURANCE = re.compile(
    r"\bSSAE\b|\bAT-C\b|\bAICPA\b|\bSOC[ -]?[123]\b|\bSOC (?:report|audit|examination)|\battestation"
    r"|\bsub-?service|\bservice (?:organi[sz]ation|auditor)|\bcarv(?:e|es|ed|ing)[ -]?out"
    r"|\bCUECs?\b|\buser entity control|\bbridge letter"
    r"|\b(?:un)?(?:qualified|modified) opinion|\badverse opinion|\bdisclaimer of opinion"
    r"|\bagreed[- ]upon procedures|\bpro forma|\bfinancial (?:forecast|projection)"
    r"|\brepresentation letter|\btype (?:1|2|I|II) report", re.IGNORECASE)
MAX_SUMMARY_CHUNKS = 20      # about 4,000 tokens
STOPWORDS = frozenset(
    "a an and are as at be by can does do for from has have how if in into is it its may of on or our "
    "over s should that the their there they this to under us we what when which who why will with "
    "ssae 18 c section standard say says mean cover covers explain".split())


def words(text: str) -> set[str]:
    """Distinct words for matching, with plural endings removed."""
    found = set(re.findall(r"[a-z0-9]+", text.lower())) - STOPWORDS
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in found}


def by_shared_words(query: str, topics: dict[str, str]) -> list[str]:
    """Topic titles, most relevant first. A word counts for more the fewer topics use it, and
    double when it is in the title."""
    bodies = {title: words(text) for title, text in topics.items()}
    seen_in = Counter(w for body in bodies.values() for w in body)
    asked = words(query)

    def score(title: str) -> float:
        heading = words(title)
        return sum(log(len(topics) / seen_in[w]) * (2 if w in heading else 1)
                   for w in asked & bodies[title])
    return sorted(topics, key=score, reverse=True)


def assurance_summary(store, query: str) -> list[Document]:
    """The SSAE 18 summary's best topics, each complete, for a question about assurance reports."""
    if not ASSURANCE.search(query) or SSAE_18_SUMMARY not in corpus_frameworks():
        return []
    where = {"framework": SSAE_18_SUMMARY}
    got = store.get(where=where, include=["documents", "metadatas"])
    parts: dict[str, list[Document]] = {}
    for d, m in zip(got["documents"], got["metadatas"], strict=True):
        parts.setdefault(m.get("title", ""), []).append(Document(page_content=d, metadata=dict(m)))
    if not parts:
        return []
    near = store.similarity_search_with_score(query, k=len(got["documents"]), filter=where)
    by_meaning = list(dict.fromkeys(d.metadata.get("title", "") for d, _ in near))
    by_words = by_shared_words(
        query, {title: " ".join(d.page_content for d in ds) for title, ds in parts.items()})
    # Reciprocal rank fusion: near the top of either list is enough to be chosen.
    rank = Counter()
    for ordering in (by_meaning, by_words):
        for n, title in enumerate(ordering):
            rank[title] += 1 / (10 + n)
    docs: list[Document] = []
    for title, _ in rank.most_common():
        if len(docs) + len(parts[title]) > MAX_SUMMARY_CHUNKS:
            break
        for d in sorted(parts[title], key=lambda d: d.metadata.get("part", 0)):
            d.metadata["coverage"] = "one topic of several under this section"
            docs.append(d)
    return docs


def retrieve(store, query: str, groups: tuple | None = None) -> list[Document]:
    """Controls named in the query, then each publication's best candidates, ranked together
    and capped per publication.

    Takes the store as an argument rather than reaching for one, so the retrieval strategy -
    which publications are searched, and how their results are merged - can be tested without
    a vector store, an embedder or an API key.
    """
    picked: list[Document] = lookup(store, query)
    named = {d.page_content for d in picked}
    for publications, budget, cap in groups or retrieval_groups():
        scored = []
        for framework in publications:
            scored += store.similarity_search_with_score(
                query, k=PER_FRAMEWORK_CANDIDATES, filter={"framework": framework})
        picked.extend(d for d in pick(scored, budget, cap) if d.page_content not in named)
    return picked


# * SEARCH PLAN
#
# "An agent merges pull requests on its own - which controls apply?" is several questions:
# who may approve, what access it needs, how it is stopped. One embedding of the whole
# sentence lands near none of them. So a scenario is split into the topics a control would
# be written about, and each is searched.

MAX_TOPICS = 5


class SearchPlan(BaseModel):
    question: str = Field(description="The user's question rewritten to stand alone. Do not answer it.")
    topics: list[str] = Field(description=(
        f"1 to {MAX_TOPICS} short search phrases, each one control objective in the words a "
        "control catalogue would use, e.g. 'least privilege for service accounts'. A question "
        "about one subject needs one phrase. A scenario needs one per distinct risk it raises."))


def retrieve_plan(store, question: str, topics: list[str]) -> list[Document]:
    """The question's own results, then each topic's, without duplicates. The assurance
    standards are searched once: they explain SOC reports, not the risks in a scenario."""
    docs = assurance_summary(store, question) + retrieve(store, question)
    for topic in topics[:MAX_TOPICS]:
        docs += retrieve(store, topic, groups=retrieval_groups()[:1])
    return list({d.page_content: d for d in reversed(docs)}.values())[::-1]


def missing_publications(store) -> list[str]:
    """Publications whose source file is on disk but which the index holds nothing from.

    load_corpus() emits publications in a fixed order, so a build that was interrupted
    leaves the later ones absent and shows up here too.
    """
    return [fw for fw in available_frameworks()
            if not store.get(where={"framework": fw}, limit=1, include=[])["ids"]]


def edited_summaries(store) -> set[str]:
    """Our own summaries whose file no longer matches what the index holds.

    They are edited by hand, and an edit that leaves the number of passages unchanged would
    otherwise go on being answered from the old wording.
    """
    current: dict[str, list[str]] = {}
    for d in summary_documents():
        current.setdefault(d.metadata["framework"], []).append(d.page_content)
    return {fw for fw, texts in current.items() if fw in available_frameworks()
            and sorted(store.get(where={"framework": fw}, include=["documents"])["documents"])
            != sorted(texts)}


class LocalEmbeddings(Embeddings):
    """Chroma's default local embedder, remembering recent questions.

    One question is searched once per publication, and Chroma embedded it afresh each time:
    about 30 times a turn, which took most of a minute on the deployed single CPU.
    """

    def __init__(self):
        from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
        self._embed = DefaultEmbeddingFunction()
        self._query = lru_cache(maxsize=256)(lambda text: self.embed_documents([text])[0])

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(x) for x in vector] for vector in self._embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self._query(text)


# Chroma cannot be opened twice at once in one process: visitors whose first questions arrived
# together got "Could not connect to tenant" instead of an answer.
_STORE_LOCK = RLock()


def get_vectorstore(persist_directory: Path = VECTORSTORE_DIR):
    """The Chroma store, opened by one caller at a time. See _open_vectorstore."""
    with _STORE_LOCK:
        return _open_vectorstore(persist_directory)


def _open_vectorstore(persist_directory: Path):
    """Connect to the Chroma store, building it on first use and completing a partial one.

    Chunks are sized to the embedder's 256-word-piece window by agents/corpus.py, so
    nothing is silently truncated out of the index.
    """
    # Imported here rather than at module scope. langchain_chroma pulls in chromadb and
    # onnxruntime, which is the single heaviest import in this process, and team.py imports
    # this module at startup to build the worker. Deferring it means a visitor who never asks
    # a framework question never pays for it.
    from langchain_chroma import Chroma

    store = Chroma(
        embedding_function=LocalEmbeddings(),
        persist_directory=str(persist_directory),
    )
    # Checking only for an empty store is not enough. An index built before the PDFs were
    # downloaded held the 12 ISO chunks and nothing else, was not empty, and so was reused
    # for good: every NIST question retrieved ISO text and the turn never resolved.
    #
    # Publications the corpus no longer includes are removed, so text we stopped using does
    # not stay on disk in the index.
    retired = store.get(where={"framework": {"$nin": corpus_frameworks()}}, include=[])["ids"]
    for i in range(0, len(retired), 500):
        store.delete(ids=retired[i:i + 500])
    edited = edited_summaries(store)
    if edited or missing_publications(store):
        docs = load_corpus()                      # read first: if this fails, keep the old index
        # Embed only publications the index holds none or part of; embedding all of them takes
        # minutes, and adding one short file should not.
        by_framework: dict[str, list[Document]] = {}
        for d in docs:
            by_framework.setdefault(d.metadata["framework"], []).append(d)
        held = {fw: store.get(where={"framework": fw}, include=[])["ids"] for fw in by_framework}
        redo = [fw for fw, ds in by_framework.items() if fw in edited or len(held[fw]) != len(ds)]
        docs = [d for fw in redo for d in by_framework[fw]]
        stale = [i for fw in redo for i in held[fw]]
        print(f"  indexing {', '.join(redo)}")
        for i in range(0, len(stale), 500):
            store.delete(ids=stale[i:i + 500])
        for i in range(0, len(docs), 500):        # batch so the first build shows progress
            store.add_documents(docs[i:i + 500])
            print(f"  embedded {min(i + 500, len(docs))}/{len(docs)} chunks")
    return store


def create_controls_framework_expert(llm, k: int = 6):
    """Returns a runnable taking {"question", "chat_history", and optionally "guidance" and
    "on_retrieve"}. `guidance` is the supervisor's note on a second call.

    `on_retrieve` is called with the retrieved documents before the answer is written. This
    worker reaches its evidence through the vector store rather than through a tool, so
    without that hook the evidence log for a framework question would be empty - which would
    read as though nothing had been consulted, when in fact the answer is the only kind here
    that is grounded in cited text.
    """
    store = None  # built lazily on first call so the team constructs offline

    def get_store():
        nonlocal store
        if store is None:
            store = get_vectorstore()
        return store

    # Step 1 - make the question stand alone and decide what to search for
    plan_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "You plan searches of a library of security and AI-governance controls. Use the chat "
         "history to make the latest question stand alone, then list the topics to search. For "
         "AI agents acting on their own, consider human approval of irreversible actions, "
         "deactivation or kill switch, least privilege, separation of duties and change control, "
         "and include those the question raises.{guidance}"),
        MessagesPlaceholder("chat_history"),
        ("human", "{question}\n\nPlan the searches for this question."),
    ])
    planner = plan_prompt | llm.with_structured_output(SearchPlan, method="json_schema")

    # Step 2 - answer only from retrieved controls, citing control IDs
    qa_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "You are a security compliance controls expert supporting a Technical Program "
         "Manager. Answer using ONLY the control text below. Cite control IDs in the form "
         "[FRAMEWORK CONTROL-ID] (e.g. [NIST 800-53 AC-6], [ISO 27001 A.8.2], [SSAE 18 Summary "
         "AT-C Section 205], [NIST AI RMF GOVERN 1.1]). When a finding "
         "maps to controls in several frameworks, list all of them. "
         f"'{INTERNAL_AGENT_GOVERNANCE}' is the organisation's own paraphrase and agent manifest "
         f"standard, not NIST's text: cite it under that name. Where its passages appear below and the "
         "question concerns AI agents, use them. "
         f"'{SSAE_18_SUMMARY}' is the organisation's own paraphrase, not the AICPA's text: cite it "
         "under that name, put its points in your own words, and never put its sentences in "
         "quotation marks: a reader would take them for the standard's. If asked for exact "
         "wording, say the standard's text is not held and give the paragraph to look up. Cite a control only if its text appears "
         "below. If the context does not "
         "cover the question, say the retrieved text does not cover it. Do NOT infer from "
         "the passages you were given that a control is absent from the corpus: you see a "
         "handful retrieved for this question, not the index, and cannot tell something not "
         "held from something not retrieved. The exception is a control marked 'complete "
         "text': all its passages are below, so answer from it without caveats about "
         "retrieval, and summarise its requirements in full.\n"
         "The index holds exactly these publications: {held}. Anything outside that list is "
         "not available to you - notably the SOC 2 Trust Services Criteria, whose text is "
         "AICPA copyright. If asked what a criterion or a standard outside the list requires, "
         "say plainly that its text is not held here and answer with the nearest equivalent "
         "control from the list, cited as usual."
         + HOUSE_FORMAT +
         "\nCONTROL TEXT:\n{context}"),
        MessagesPlaceholder("chat_history"),
        ("human", "{question}"),
    ])

    def format_docs(docs: list[Document]) -> str:
        return "\n\n".join(
            f"[{d.metadata.get('framework')} {d.metadata.get('control', '')}"
            + "]\n"
            # Kept outside the brackets, or it is copied into the citation.
            + (f"({d.metadata['coverage']})\n" if d.metadata.get("coverage") else "")
            + d.page_content
            for d in docs
        )

    def invoke(inputs: dict) -> str:
        chat_history: list[BaseMessage] = inputs.get("chat_history", [])
        question = inputs["question"]
        guidance = inputs.get("guidance", "")
        if named_controls(question) and not chat_history:
            standalone, topics = question, []          # it already says what to fetch
        else:
            plan = planner.invoke({"question": question, "chat_history": chat_history,
                                   "guidance": f"\n\n{guidance}" if guidance else ""})
            standalone, topics = plan.question, plan.topics
        # The rewrite may drop an id the user typed, so the original question is kept too.
        search = standalone if standalone == question else f"{standalone}\n{question}"
        docs = retrieve_plan(get_store(), search, topics)
        if inputs.get("on_retrieve"):
            inputs["on_retrieve"](docs)
        chain = qa_prompt | llm | StrOutputParser()
        return chain.invoke({
            "context": format_docs(docs),
            "question": f"{standalone}\n\n({guidance})" if guidance else standalone,
            "chat_history": chat_history,
            "held": ", ".join(corpus_frameworks()),
        })

    return invoke
