# *** CONTROLS FRAMEWORK EXPERT (RAG) ***
#
# Retrieval-augmented generation over control text from NIST 800-53, the NIST AI RMF,
# NIST CSF 2.0, ISO 27001 Annex A, and SSAE 18 for how third-party assurance works.
#
# Each "## <CONTROL-ID> - <title>" section becomes one chunk, so retrieval returns
# whole controls and the answer can cite control IDs.

from collections import Counter
from pathlib import Path

from langchain_core.documents import Document
from langchain_core.messages import BaseMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from .config import VECTORSTORE_DIR
from .corpus import corpus_frameworks, load_corpus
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
]
STANDARDS = ["SSAE No. 18"]          # how third-party assurance works, not what we are assessed against
K_FRAMEWORK = 4          # what the bank is assessed against
K_STANDARD = 3           # SSAE 18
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

    CORPUS_EXCLUDE can remove a publication - the deployed image drops SSAE 18 - and
    searching for one that is not there costs a query per turn and returns nothing. A group
    left with no publications hands its budget to the first surviving group rather than
    losing it, so excluding a publication does not quietly shrink the context for every
    question: without that, dropping SSAE 18 would take retrieval from 7 passages to 4.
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


def retrieve(store, query: str) -> list[Document]:
    """Each publication's best candidates, ranked together and capped per publication.

    Takes the store as an argument rather than reaching for one, so the retrieval strategy -
    which publications are searched, and how their results are merged - can be tested without
    a vector store, an embedder or an API key.
    """
    picked: list[Document] = []
    for publications, budget, cap in retrieval_groups():
        scored = []
        for framework in publications:
            scored += store.similarity_search_with_score(
                query, k=PER_FRAMEWORK_CANDIDATES, filter={"framework": framework})
        picked.extend(pick(scored, budget, cap))
    return picked


def get_vectorstore(persist_directory: Path = VECTORSTORE_DIR):
    """Connect to the Chroma store, building it on first use.

    Chunks are sized to the embedder's 256-word-piece window by agents/corpus.py, so
    nothing is silently truncated out of the index.
    """
    # Imported here rather than at module scope. langchain_chroma pulls in chromadb and
    # onnxruntime, which is the single heaviest import in this process, and team.py imports
    # this module at startup to build the worker. Deferring it means a visitor who never asks
    # a framework question never pays for it.
    from langchain_chroma import Chroma

    store = Chroma(
        embedding_function=None,  # Chroma default local embedder - see note above
        persist_directory=str(persist_directory),
    )
    if store._collection.count() == 0:
        docs = load_corpus()
        for i in range(0, len(docs), 500):        # batch so the first build shows progress
            store.add_documents(docs[i:i + 500])
            print(f"  embedded {min(i + 500, len(docs))}/{len(docs)} chunks")
    return store


def create_controls_framework_expert(llm, k: int = 6):
    """Returns a runnable taking {"question", "chat_history", and optionally "on_retrieve"}.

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

    # Step 1 - rewrite the question so it stands alone (history-aware, as in 04)
    contextualize_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "Given the chat history and the latest user question, reformulate the question "
         "as a standalone question about security or AI-governance controls. Do NOT answer "
         "it. If it is already standalone, return it unchanged."),
        MessagesPlaceholder("chat_history"),
        ("human", "{question}"),
    ])
    contextualize = contextualize_prompt | llm | StrOutputParser()

    # Step 2 - answer only from retrieved controls, citing control IDs
    qa_prompt = ChatPromptTemplate.from_messages([
        ("system",
         "You are a security compliance controls expert supporting a Technical Program "
         "Manager. Answer using ONLY the control text below. Cite control IDs in the form "
         "[FRAMEWORK CONTROL-ID] (e.g. [NIST 800-53 AC-6], [ISO 27001 A.8.2], [SSAE 18 AT-C "
         "Section 205], [NIST AI RMF GOVERN 1.1]). When a finding "
         "maps to controls in several frameworks, list all of them. If the context does not "
         "cover the question, say the retrieved text does not cover it. Do NOT infer from "
         "the passages you were given that a control is absent from the corpus: you see a "
         "handful retrieved for this question, not the index, and cannot tell something not "
         "held from something not retrieved.\n"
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
            f"[{d.metadata.get('framework')} {d.metadata.get('control', '')}]\n{d.page_content}"
            for d in docs
        )

    def invoke(inputs: dict) -> str:
        chat_history: list[BaseMessage] = inputs.get("chat_history", [])
        question = inputs["question"]
        standalone = contextualize.invoke({"question": question, "chat_history": chat_history}) if chat_history else question
        docs = retrieve(get_store(), standalone)
        if inputs.get("on_retrieve"):
            inputs["on_retrieve"](docs)
        chain = qa_prompt | llm | StrOutputParser()
        return chain.invoke({
            "context": format_docs(docs),
            "question": standalone,
            "chat_history": chat_history,
            "held": ", ".join(corpus_frameworks()),
        })

    return invoke
