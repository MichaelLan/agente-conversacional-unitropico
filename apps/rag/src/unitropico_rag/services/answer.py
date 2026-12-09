import asyncio
import json
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from math import isfinite
from typing import Any, Protocol, get_args

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.runnables import Runnable, RunnableLambda, RunnablePassthrough

from unitropico_rag.core.logger import logger
from unitropico_rag.domain.answer import (
    PRE_GENERATION_REASONS,
    AbstentionReason,
    AnswerCandidate,
    AnswerCitation,
    AnswerDiagnostics,
    AnswerQuery,
    AnswerResult,
    ConversationTurn,
    FollowupStrategy,
    StandaloneQuestion,
)
from unitropico_rag.domain.evidence import (
    Evidence,
    RetrievalQuery,
    RetrievalResult,
    is_admissible,
)
from unitropico_rag.domain.generation import (
    GenerationError,
    TextGenerator,
    TokenUsage,
)
from unitropico_rag.domain.text import (
    count_content_words,
    fold,
    has_welfare_vocabulary,
)
from unitropico_rag.services.broad import (
    BROAD_FAMILY_QUERIES,
    FOMENTO_FAMILY_QUERY,
    is_broad_welfare_question,
    is_fomento_question,
    merge_with_representation,
)
from unitropico_rag.services.chat_model import GeneratorChatModel, message_usage
from unitropico_rag.services.diversity import diversify
from unitropico_rag.services.fusion import reciprocal_rank_fusion
from unitropico_rag.services.prompt import (
    DEFAULT_REFERRAL,
    REWRITE_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_answer_prompt,
    build_rewrite_prompt,
)
from unitropico_rag.services.quotes import display_quote, match_quote
from unitropico_rag.services.retrieval import AsyncEvidenceCatalog
from unitropico_rag.services.small_talk import (
    is_conversation_small_talk,
    is_small_talk,
)

# concat rule: a question of at most this many whitespace-separated words is
# treated as a follow-up and prefixed with the last user question of history.
CONCAT_MAX_WORDS = 10
# Same bound as RetrievalQuery.question.
MAX_RETRIEVAL_CHARS = 500
# Same bound as RetrievalQuery.limit.
MAX_RETRIEVAL_LIMIT = 20
# Standalone rewrite + extra retrieval must finish this many seconds after the
# request starts; otherwise the original retrieval is used. Bounds the worst
# case to about max(retrieval, 12 s) + generation (gateway timeout 20 s),
# well under the API's 45 s service-binding timeout.
EXPANSION_DEADLINE_SECONDS = 12.0


class EvidenceRetrieval(Protocol):
    """Return admissible evidence for one retrieval query."""

    async def query(self, request: RetrievalQuery) -> RetrievalResult:
        """Retrieve and revalidate evidence or report unavailable/abstained."""
        ...


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON keys through the standard parser, without repairing."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


_PRIVATE_USE = "[\ue000-\uf8ff]"
# Provider citation markers ("citeturn0", "filecite" + "turn0file0", often
# wrapped in private-use characters) must never reach the student.
_PROVIDER_MARKER = re.compile(
    f"{_PRIVATE_USE}*(?:file)?cite(?:{_PRIVATE_USE}*turn\\d+(?:[a-z]+\\d+)?)+"
    f"{_PRIVATE_USE}*"
)
_STRAY_PRIVATE_USE = re.compile(f"{_PRIVATE_USE}+")


def strip_provider_markers(text: str) -> str:
    """Remove provider citation markers and stray private-use characters."""
    text = _PROVIDER_MARKER.sub("", text)
    text = _STRAY_PRIVATE_USE.sub("", text)
    return "\n".join(" ".join(line.split()) for line in text.strip().split("\n"))


def is_incomplete(answer: str) -> bool:
    """Whether the answer was cut right after announcing a list ("...:")."""
    return answer.rstrip().endswith(":")


def normalize_whitespace(text: str) -> str:
    """Collapse every run of Unicode whitespace to one space and trim the ends."""
    return " ".join(text.split())


def _pages(item: Evidence) -> str:
    """Render the physical page range as shown to the model."""
    if item.page_start == item.page_end:
        return str(item.page_start)
    return f"{item.page_start}-{item.page_end}"


def _source(item: Evidence) -> dict[str, object]:
    """Describe one source with catalog metadata for the prompt."""
    return {
        "chunk_id": item.chunk_id,
        "titulo": item.document_title,
        "version": item.version_label,
        "vigencia": item.validity_label,
        "vigente_desde": item.effective_from and item.effective_from.isoformat(),
        "vigente_hasta": item.effective_until and item.effective_until.isoformat(),
        "paginas": _pages(item),
        "seccion": item.section,
        "texto": item.text,
    }


class _Abstention(Exception):
    """Stop the chain with a controlled abstention reason (internal signal)."""

    def __init__(self, reason: AbstentionReason, usage: TokenUsage | None):
        """Store the reason and the provider usage already incurred."""
        super().__init__(reason)
        self.reason, self.usage = reason, usage


class _Unavailable(Exception):
    """Stop the chain as unavailable after generation was attempted."""

    def __init__(self, phase: str):
        """Store the failing phase."""
        super().__init__(phase)
        self.phase = phase


@dataclass
class _Trace:
    """Per-request phase timestamps and usage for the metrics log (no content)."""

    started: float
    retrieved: float | None = None
    chain_started: float | None = None
    generated: float | None = None
    usage: TokenUsage | None = None
    sources: int = 0
    followup_used: str = "none"
    followup_fallback: bool = False
    rewrite_started: float | None = None
    rewrite_ended: float | None = None
    rewrite_usage: TokenUsage | None = None
    threshold: str = "off"
    dropped_citations: int = 0
    retrieval_started: float | None = None
    retrieval_question: str | None = None
    fused: bool = False
    deadline: float = 0.0


def _duration(start: float | None, end: float | None) -> float | None:
    """Return a duration in milliseconds, or None when the phase did not run."""
    if start is None or end is None:
        return None
    return (end - start) * 1000


def _ms(value: float | None) -> str:
    """Format an optional duration in milliseconds (``-`` when absent)."""
    return "-" if value is None else f"{value:.1f}"


def _sum_tokens(*usages: TokenUsage | None) -> int | None:
    """Add the known ``total_tokens``; None when no usage reports one."""
    totals = [u.total_tokens for u in usages if u and u.total_tokens is not None]
    return sum(totals) if totals else None


def fuse_results(
    first: RetrievalResult, second: RetrievalResult, *, rrf_k: int = 60
) -> RetrievalResult:
    """RRF-fuse two evidence lists by chunk id (first list wins ties).

    Used to combine retrieval with the student's question and with its
    rewrite. ``relevance`` is the best known semantic score of either.
    """
    lists = [r.evidence for r in (first, second) if r.status == "evidence_found"]
    if not lists:
        return first
    by_id = {}
    for evidence in lists:
        for item in evidence:
            by_id.setdefault(item.chunk_id, item)
    order = reciprocal_rank_fusion(
        [[item.chunk_id for item in evidence] for evidence in lists], k=rrf_k
    )
    scores = [r.relevance for r in (first, second) if r.relevance is not None]
    return RetrievalResult(
        "evidence_found",
        tuple(by_id[chunk_id] for chunk_id in order),
        max(scores) if scores else None,
    )


def _count(value: int | None) -> str:
    """Format an optional token count."""
    return "-" if value is None else str(value)


def _last_user_question(history: Sequence[ConversationTurn]) -> str | None:
    """Return the most recent user turn of the history, if any."""
    for turn in reversed(history):
        if turn.role == "user":
            return turn.content
    return None


def concat_question(query: AnswerQuery) -> str | None:
    """Apply the ``concat`` rule; return None when it does not apply.

    Rule: if the history has a user turn and the current question has at most
    ``CONCAT_MAX_WORDS`` whitespace-separated words, the retrieval question is
    ``"<last user question> <current question>"`` (whitespace collapsed). The
    previous question is cut from its end so the result stays within
    ``MAX_RETRIEVAL_CHARS``; the current question is never cut.
    """
    previous = _last_user_question(query.history)
    if previous is None or len(query.question.split()) > CONCAT_MAX_WORDS:
        return None
    budget = MAX_RETRIEVAL_CHARS - len(query.question) - 1
    prefix = normalize_whitespace(previous)[: max(budget, 0)].strip()
    if not prefix:
        return None
    return f"{prefix} {query.question}"


# Bounds of the dropped-citation log fields (model output, never user text).
DROPPED_QUOTE_LOG_CHARS = 200
DROPPED_CHUNK_ID_LOG_CHARS = 100


def log_dropped_citation(chunk_id: str, reason: str, quote: str) -> None:
    """Log one dropped citation as a JSON object (WARNING) for diagnosis.

    Fields: ``chunk_id`` (as the model wrote it, cut to 100 chars), ``reason``
    (``unknown_chunk``, ``duplicate_chunk`` or ``quote_not_literal``) and the
    rejected ``quote`` cut to ``DROPPED_QUOTE_LOG_CHARS``. The quote is the
    model's copy of corpus text; the question, history and answer are never
    logged. JSON encoding keeps newlines or quotes in model output from
    forging log lines.
    """
    payload = {
        "chunk_id": str(chunk_id)[:DROPPED_CHUNK_ID_LOG_CHARS],
        "reason": reason,
        "quote": str(quote)[:DROPPED_QUOTE_LOG_CHARS],
    }
    logger.warning(
        "answer_citation_dropped %s", json.dumps(payload, ensure_ascii=False)
    )


class _InvalidRewrite(ValueError):
    """The rewrite model returned something that is not a usable question."""


class AnswerService:
    """Retrieve, generate once, validate citations and re-read current publication.

    Generation and validation run as one async LCEL chain::

        prompt (ChatPromptTemplate) -> chat model (BaseChatModel)
            -> strict parser -> citation check -> catalog revalidation

    The chat model is any LangChain ``BaseChatModel``; a plain
    ``TextGenerator`` (``GatewayClient``) is wrapped in ``GeneratorChatModel``.
    Only ``ainvoke`` is used (no threads in Workers). Literal quotes and the
    fixed prompt do not guarantee semantic grounding or prompt-injection
    resistance. No retries occur. Logs never include questions, history,
    answers or provider payloads; the only corpus-derived text logged is the
    rejected quote of a dropped citation (``answer_citation_dropped``, WARNING,
    at most 200 chars, see ``log_dropped_citation``). ``answer_metrics`` (INFO)
    records only
    status, reason, phase latencies, source count, token counts, the follow-up
    strategy/fallback, the relevance-gate outcome and the number of dropped
    (invalid or duplicate) citations.

    Retrieval question (``followup_strategy``): ``none`` uses the current
    question; ``concat`` applies ``concat_question``; ``rewrite`` asks
    ``rewriter`` (a chat model with the ``StandaloneQuestion`` schema) for a
    standalone question via its own LCEL chain and falls back to ``concat`` on
    any failure, timeout or invalid output. Generation always receives the
    original question plus history. ``min_relevance`` (None = off) abstains
    with ``no_evidence`` when the best semantic score of the evidence is
    below it; unscored evidence (no semantic channel) is not gated.

    Standalone questions (no history, ``rewrite`` strategy) may also be
    rewritten into corpus vocabulary and the rewrite retrieved and RRF-fused
    with the original retrieval (``fuse_results``):

    - short (``rewrite_short_max_words`` > 0, at most that many content
      words): the rewrite runs concurrently with the original retrieval
      (``followup_used=expand``);
    - weak (``rewrite_weak_min_candidates`` > 0): the original retrieval runs
      first and the rewrite only follows when it looks weak, i.e. no evidence,
      no lexical (FTS5) hit or fewer than that many candidates
      (``followup_used=expand_weak``).

    Both paths must finish the rewrite and the extra retrieval within
    ``expansion_deadline`` seconds of the request start; a failed, identical,
    late or unretrievable rewrite keeps the original retrieval. The weak path
    is skipped when the original retrieval has no lexical hit and the question
    has no welfare vocabulary (``_off_topic``).

    Broad standalone questions (``broad_per_family`` > 0 and
    ``is_broad_welfare_question``: "becas", "¿qué apoyos hay?") skip the
    rewrite: the question and every ``broad_queries`` family query are
    retrieved concurrently and merged with ``merge_with_representation``
    (``followup_used=broad``), so each program family holds evidence slots.

    ``small_talk`` (a predicate; None disables) answers greetings, thanks,
    goodbyes and "quién eres" with the ``small_talk`` abstention before any
    retrieval or model call. With history, ``conversation_small_talk`` is
    used instead (greetings, thanks and goodbyes only; None disables), so
    follow-ups like "¿y qué más?" or "¿cómo funciona esto?" reach RAG.
    Retrieval asks for ``candidate_limit`` items (default
    ``evidence_limit``) and ``diversify`` keeps ``evidence_limit``: at most
    ``max_per_version`` chunks per version (None = no cap) and the current
    convocatoria ahead of an older competing version. Every result
    carries ``AnswerDiagnostics`` (phase times, total tokens) for the HTTP
    headers; the retrieval question is included only when the request had no
    history (a standalone rewrite), so history-derived text never leaves.
    """

    def __init__(
        self,
        retrieval: EvidenceRetrieval | None,
        generator: BaseChatModel | TextGenerator | None,
        catalog: AsyncEvidenceCatalog | None,
        *,
        max_input_chars: int,
        evidence_limit: int = 5,
        system_prompt: str = SYSTEM_PROMPT,
        referral: str = DEFAULT_REFERRAL,
        clock: Callable[[], date] = date.today,
        timer: Callable[[], float] = time.perf_counter,
        followup_strategy: FollowupStrategy = "none",
        rewriter: BaseChatModel | TextGenerator | None = None,
        rewrite_timeout: float = 8.0,
        rewrite_system_prompt: str = REWRITE_SYSTEM_PROMPT,
        min_relevance: float | None = None,
        rewrite_short_max_words: int = 0,
        small_talk: Callable[[str], bool] | None = is_small_talk,
        candidate_limit: int | None = None,
        max_per_version: int | None = None,
        rewrite_weak_min_candidates: int = 0,
        conversation_small_talk: Callable[[str], bool]
        | None = is_conversation_small_talk,
        expansion_deadline: float = EXPANSION_DEADLINE_SECONDS,
        broad_per_family: int = 0,
        broad_queries: Sequence[str] = BROAD_FAMILY_QUERIES,
    ) -> None:
        """Receive explicit ports and limits; absent ports never produce answers."""
        if (
            followup_strategy not in get_args(FollowupStrategy)
            or type(rewrite_timeout) not in (int, float)
            or not isfinite(rewrite_timeout)
            or not 0 < rewrite_timeout <= 60
            or not rewrite_system_prompt.strip()
            or type(expansion_deadline) not in (int, float)
            or not isfinite(expansion_deadline)
            or not 0 < expansion_deadline <= 60
            or (
                min_relevance is not None
                and (
                    type(min_relevance) not in (int, float)
                    or not isfinite(min_relevance)
                    or not 0 < min_relevance <= 1
                )
            )
            or (
                followup_strategy == "rewrite"
                and generator is not None
                and rewriter is None
            )
        ):
            raise ValueError("invalid answer service configuration")
        if (
            type(max_input_chars) is not int
            or max_input_chars < 1
            or type(evidence_limit) is not int
            or not 1 <= evidence_limit <= 20
            or not system_prompt.strip()
            or not referral.strip()
            or type(rewrite_short_max_words) is not int
            or not 0 <= rewrite_short_max_words <= 50
            or (
                candidate_limit is not None
                and (
                    type(candidate_limit) is not int
                    or not evidence_limit <= candidate_limit <= MAX_RETRIEVAL_LIMIT
                )
            )
            or (
                max_per_version is not None
                and (type(max_per_version) is not int or max_per_version < 1)
            )
            or type(rewrite_weak_min_candidates) is not int
            or not 0
            <= rewrite_weak_min_candidates
            <= (candidate_limit or evidence_limit)
            or type(broad_per_family) is not int
            or not 0 <= broad_per_family <= evidence_limit
            or not all(isinstance(q, str) and q.strip() for q in broad_queries)
            or any(len(q) > MAX_RETRIEVAL_CHARS for q in broad_queries)
        ):
            raise ValueError("invalid answer service configuration")
        if generator is not None and not isinstance(generator, BaseChatModel):
            generator = GeneratorChatModel(generator=generator)
        self._retrieval, self._model, self._catalog = retrieval, generator, catalog
        self._max_input_chars, self._evidence_limit = max_input_chars, evidence_limit
        self._system_prompt, self._referral = system_prompt, referral
        self._clock, self._timer = clock, timer
        self._strategy, self._min_relevance = followup_strategy, min_relevance
        self._rewrite_timeout = rewrite_timeout
        self._short_words, self._small_talk = rewrite_short_max_words, small_talk
        self._candidate_limit = candidate_limit or evidence_limit
        self._max_per_version = max_per_version
        self._weak_min = rewrite_weak_min_candidates
        self._conversation_small_talk = conversation_small_talk
        self._expansion_deadline = expansion_deadline
        self._broad_per_family = broad_per_family
        self._broad_queries = tuple(broad_queries)
        self._rewrite_chain: Runnable[dict[str, Any], str] | None = None
        if rewriter is not None and followup_strategy == "rewrite":
            if not isinstance(rewriter, BaseChatModel):
                rewriter = GeneratorChatModel(generator=rewriter)
            self._rewrite_chain = RunnablePassthrough.assign(
                message=build_rewrite_prompt(rewrite_system_prompt) | rewriter
            ) | RunnableLambda(self._aparse_rewrite, name="parse_rewrite")
        self._prompt = build_answer_prompt(system_prompt)
        self._chain: Runnable[dict[str, Any], AnswerResult] | None = None
        self._generation: Runnable[dict[str, Any], BaseMessage] | None = None
        if generator is not None:
            self._generation = self._prompt | generator
            self._chain = (
                RunnablePassthrough.assign(message=self._generation)
                | RunnableLambda(self._aparse, name="parse_candidate")
                | RunnableLambda(self._averify, name="verify_citations")
                | RunnableLambda(self._arevalidate, name="revalidate_catalog")
            )

    @property
    def chain(self) -> Runnable[dict[str, Any], AnswerResult] | None:
        """Return the generation/validation chain (None when unconfigured)."""
        return self._chain

    @property
    def rewrite_chain(self) -> Runnable[dict[str, Any], str] | None:
        """Return the standalone-question chain (None unless ``rewrite``)."""
        return self._rewrite_chain

    def _unavailable(self, phase: str, attempted: bool = False) -> AnswerResult:
        """Build a referral-bearing unavailable result and log its phase."""
        logger.warning("answer_unavailable phase=%s", phase)
        return AnswerResult(
            "unavailable", referral=self._referral, generation_attempted=attempted
        )

    def _abstain(
        self, reason: AbstentionReason, usage: TokenUsage | None = None
    ) -> AnswerResult:
        """Build a referral-bearing abstention with a controlled reason."""
        logger.info("answer_abstained reason=%s", reason)
        return AnswerResult(
            "abstained",
            reason=reason,
            referral=self._referral,
            generation_attempted=reason not in PRE_GENERATION_REASONS,
            usage=usage,
        )

    async def _retrieval_question(self, query: AnswerQuery, trace: _Trace) -> str:
        """Return the text used for retrieval according to ``followup_strategy``.

        Without history every strategy uses the current question unchanged.
        ``trace.followup_used`` records which rule produced the text.
        """
        if self._strategy == "none" or not query.history:
            return query.question
        if self._strategy == "rewrite" and self._rewrite_chain is not None:
            question = await self._try_rewrite(query, trace)
            if question is not None:
                trace.followup_used = "rewrite"
                return question
        combined = concat_question(query)
        if combined is None:
            return query.question
        trace.followup_used = "concat"
        return combined

    async def _try_rewrite(self, query: AnswerQuery, trace: _Trace) -> str | None:
        """Run the rewrite; on any failure log the code and return None."""
        trace.rewrite_started = self._timer()
        try:
            return await self._rewrite(query, trace)
        except Exception as error:  # Any rewrite failure falls back.
            if isinstance(error, GenerationError):
                code = error.code
            elif isinstance(error, TimeoutError):
                code = "timeout"
            elif isinstance(error, ValueError | TypeError | RecursionError):
                code = "invalid_output"
            else:
                code = type(error).__name__
            logger.warning("answer_rewrite_fallback error=%s", code)
            trace.followup_fallback = True
            return None
        finally:
            trace.rewrite_ended = self._timer()

    def _standalone_rewrite(self, query: AnswerQuery) -> bool:
        """Whether a standalone question may be rewritten for retrieval."""
        return (
            not query.history
            and self._strategy == "rewrite"
            and self._rewrite_chain is not None
        )

    def _expands(self, query: AnswerQuery) -> bool:
        """Whether a standalone question is short enough to rewrite in parallel."""
        return (
            self._standalone_rewrite(query)
            and self._short_words > 0
            and count_content_words(query.question) <= self._short_words
        )

    def _broad(self, query: AnswerQuery) -> bool:
        """Whether a standalone question asks generically for the supports."""
        return (
            not query.history
            and self._broad_per_family > 0
            and bool(self._broad_queries)
            and is_broad_welfare_question(query.question)
        )

    def _fomento(self, query: AnswerQuery) -> bool:
        """Whether a standalone question touches tuition discounts or stimuli."""
        return (
            not query.history
            and self._broad_per_family > 0
            and bool(self._broad_queries)
            and is_fomento_question(query.question)
        )

    @staticmethod
    def _off_topic(result: RetrievalResult, question: str) -> bool:
        """Whether a weak retrieval looks off-topic: skip the rewrite pass.

        Cheap heuristic: no lexical (FTS5) hit, or no evidence at all, and no
        welfare vocabulary in the question (``has_welfare_vocabulary``). A
        rewrite cannot bring such a question (a recipe, homework) into the
        corpus, so the extra LLM call and retrieval only add latency before the
        model answers ``out_of_scope``. Unknown lexical hits (no lexical
        channel) never count as off-topic.
        """
        no_hits = result.status != "evidence_found" or result.lexical_hits == 0
        return no_hits and not has_welfare_vocabulary(question)

    def _is_weak(self, result: RetrievalResult) -> bool:
        """Whether available retrieval is weak enough to try a rewrite."""
        if result.status == "unavailable":
            return False
        if result.status != "evidence_found" or not result.evidence:
            return True
        return result.lexical_hits == 0 or len(result.evidence) < self._weak_min

    async def _retrieve(self, question: str) -> RetrievalResult:
        """Query the retrieval port; any adapter exception is unavailable."""
        try:
            return await self._retrieval.query(  # type: ignore[union-attr]
                RetrievalQuery(question=question, limit=self._candidate_limit)
            )
        except Exception as error:  # Port implementations may raise anything.
            logger.warning("answer_retrieval_error error=%s", type(error).__name__)
            return RetrievalResult("unavailable")

    async def _extra_retrieval(
        self, query: AnswerQuery, trace: _Trace, label: str
    ) -> RetrievalResult | None:
        """Rewrite the question and retrieve with it before ``trace.deadline``.

        Returns None (original retrieval only) on a failed, identical, late or
        unretrievable rewrite.
        """
        try:
            async with asyncio.timeout_at(trace.deadline):
                question = await self._try_rewrite(query, trace)
                if question is None or fold(question) == fold(query.question):
                    return None
                result = await self._retrieve(question)
        except TimeoutError:
            logger.warning("answer_expand_deadline")
            trace.followup_fallback = True
            return None
        if result.status == "unavailable":
            logger.warning("answer_expand_retrieval_unavailable")
            return None
        trace.retrieval_question = question
        trace.followup_used = label
        return result

    async def _expanded_retrieval(
        self, query: AnswerQuery, trace: _Trace
    ) -> RetrievalResult:
        """Retrieve with the question and, concurrently, with its rewrite; fuse."""
        # Original retrieval overlaps the rewrite: both start with the request.
        trace.retrieval_started = trace.started
        original, extra = await asyncio.gather(
            self._retrieve(query.question),
            self._extra_retrieval(query, trace, "expand"),
        )
        if original.status == "unavailable" or extra is None:
            return original
        trace.fused = True
        return fuse_results(original, extra)

    async def _weak_retrieval(
        self, query: AnswerQuery, trace: _Trace
    ) -> RetrievalResult:
        """Retrieve with the question; rewrite and fuse only if it is weak."""
        trace.retrieval_started = trace.started
        original = await self._retrieve(query.question)
        if not self._is_weak(original):
            return original
        if self._off_topic(original, query.question):
            logger.info("answer_expand_skipped reason=off_topic")
            return original
        extra = await self._extra_retrieval(query, trace, "expand_weak")
        if extra is None:
            return original
        trace.fused = True
        return fuse_results(original, extra)

    async def _broad_retrieval(
        self,
        query: AnswerQuery,
        trace: _Trace,
        family_queries: Sequence[str] | None = None,
    ) -> RetrievalResult:
        """Retrieve the question and each program-family query; merge fairly.

        All retrievals run concurrently (no LLM call). The merged list keeps
        the top ``broad_per_family`` items of every list near the top
        (``merge_with_representation``). A failed family query is ignored.
        """
        trace.retrieval_started = trace.started
        results = await asyncio.gather(
            self._retrieve(query.question),
            *(
                self._retrieve(question)
                for question in (
                    self._broad_queries if family_queries is None else family_queries
                )
            ),
        )
        original = results[0]
        found = [r for r in results if r.status == "evidence_found" and r.evidence]
        if original.status == "unavailable" or not found:
            return original
        trace.fused = True
        trace.followup_used = "broad"
        scores = [r.relevance for r in found if r.relevance is not None]
        return RetrievalResult(
            "evidence_found",
            merge_with_representation(
                [r.evidence for r in found], per_list=self._broad_per_family
            ),
            max(scores) if scores else None,
        )

    async def _rewrite(self, query: AnswerQuery, trace: _Trace) -> str:
        """Run the rewrite chain within ``rewrite_timeout`` seconds."""
        content = json.dumps(
            {
                "historial": [
                    {"role": turn.role, "content": turn.content}
                    for turn in query.history
                ],
                "pregunta": query.question,
            },
            ensure_ascii=False,
        )
        async with asyncio.timeout(self._rewrite_timeout):
            return await self._rewrite_chain.ainvoke(  # type: ignore[union-attr]
                {"content": content, "trace": trace}
            )

    async def _aparse_rewrite(self, state: dict[str, Any]) -> str:
        """Strictly parse ``{"question": str}``; reject blank or overlong text."""
        message = state["message"]
        if not isinstance(message, BaseMessage) or not isinstance(message.content, str):
            raise _InvalidRewrite("message")
        state["trace"].rewrite_usage = message_usage(message)
        parsed = StandaloneQuestion.model_validate(
            json.loads(message.content, object_pairs_hook=_unique_object)
        )
        question = normalize_whitespace(parsed.question)
        if not question or len(question) > MAX_RETRIEVAL_CHARS:
            raise _InvalidRewrite("question")
        return question

    def _content(
        self,
        query: AnswerQuery,
        history: list[ConversationTurn],
        sources: list[Evidence],
    ) -> str:
        """Serialize question, bounded history and sources as prompt data."""
        return json.dumps(
            {
                "pregunta": query.question,
                "historial": [
                    {"role": turn.role, "content": turn.content} for turn in history
                ],
                "fecha_consulta": self._clock().isoformat(),
                "fuentes": [_source(item) for item in sources],
            },
            ensure_ascii=False,
        )

    def _fit(
        self, query: AnswerQuery, evidence: tuple[Evidence, ...]
    ) -> tuple[str, tuple[Evidence, ...]] | None:
        """Drop oldest history, then lowest-ranked sources, until within budget."""
        history, sources = list(query.history), list(evidence)
        budget = self._max_input_chars - len(self._system_prompt)
        while True:
            content = self._content(query, history, sources)
            if len(content) <= budget:
                return content, tuple(sources)
            if history:
                history.pop(0)
            elif len(sources) > 1:
                sources.pop()
            else:
                return None

    @staticmethod
    def _candidate(message: Any, trace: _Trace) -> AnswerCandidate:
        """Parse one model message; clean the answer of provider markers."""
        if not isinstance(message, BaseMessage) or not isinstance(message.content, str):
            raise _Unavailable("generation")
        usage = trace.usage = message_usage(message)
        try:
            candidate = AnswerCandidate.model_validate(
                json.loads(message.content, object_pairs_hook=_unique_object)
            )
        except ValueError, TypeError, RecursionError:
            raise _Abstention("invalid_output", usage) from None
        if candidate.status != "answered":
            if candidate.answer is not None or candidate.citations:
                raise _Abstention("invalid_output", usage)
            if candidate.status == "out_of_scope":
                raise _Abstention("out_of_scope", usage)
            raise _Abstention("model_abstained", usage)
        if candidate.answer is None or not candidate.answer.strip():
            raise _Abstention("invalid_output", usage)
        if not candidate.citations:
            # An uncited answer is unverifiable: treat it as the model abstaining.
            raise _Abstention("model_abstained", usage)
        answer = strip_provider_markers(candidate.answer)
        if not answer:
            raise _Abstention("invalid_output", usage)
        return candidate.model_copy(update={"answer": answer})

    async def _aparse(self, state: dict[str, Any]) -> dict[str, Any]:
        """Strictly parse the model message into an ``AnswerCandidate``.

        An answer cut after ":" (announcing a list that never came) is
        regenerated once; if still incomplete, the service abstains.
        """
        trace: _Trace = state["trace"]
        trace.generated = self._timer()
        candidate = self._candidate(state["message"], trace)
        first = trace.usage
        if is_incomplete(candidate.answer):  # type: ignore[arg-type]
            logger.warning("answer_incomplete retry=true")
            retry = await self._generation.ainvoke(  # type: ignore[union-attr]
                {k: v for k, v in state.items() if k != "message"}
            )
            trace.generated = self._timer()
            candidate = self._candidate(retry, trace)
            total = _sum_tokens(first, trace.usage)
            trace.usage = TokenUsage(total_tokens=total)
            if is_incomplete(candidate.answer):  # type: ignore[arg-type]
                raise _Abstention("invalid_output", trace.usage)
        usage = trace.usage
        return {**state, "candidate": candidate, "usage": usage}

    async def _averify(self, state: dict[str, Any]) -> dict[str, Any]:
        """Keep citations with a known, unique chunk id and a literal quote.

        Invalid citations (unknown chunk id, repeated chunk, or a quote that
        ``match_quote`` rejects) are dropped and counted; the answer survives
        backed by the remaining ones. Abstain with ``invalid_citation`` only
        when no valid citation remains. Each kept quote is the matching span
        of the chunk text, never the model's spelling.
        """
        by_id = {item.chunk_id: item for item in state["sources"]}
        cited: list[tuple[Evidence, str]] = []
        dropped = 0
        for reference in state["candidate"].citations:
            chunk = by_id.get(reference.chunk_id)
            quote = None
            if chunk is None:
                reason = "unknown_chunk"
            elif any(item is chunk for item, _ in cited):
                reason = "duplicate_chunk"
            else:
                reason = "quote_not_literal"
                quote = match_quote(reference.quote, chunk.text)
            if quote is None:
                dropped += 1
                log_dropped_citation(reference.chunk_id, reason, reference.quote)
                continue
            cited.append((chunk, quote))  # type: ignore[arg-type]
        trace = state.get("trace")
        if isinstance(trace, _Trace):
            trace.dropped_citations = dropped
        if not cited:
            raise _Abstention("invalid_citation", state["usage"])
        return {**state, "cited": tuple(cited)}

    async def _arevalidate(self, state: dict[str, Any]) -> AnswerResult:
        """Re-read each cited chunk; build citations only from catalog metadata."""
        usage = state["usage"]
        citations = []
        stale = False
        try:
            for chunk, quote in state["cited"]:
                entry = await self._catalog.get_current(chunk.chunk_id)  # type: ignore[union-attr]
                if not is_admissible(chunk, entry):
                    stale = True
                    break
                citations.append(
                    AnswerCitation(
                        chunk_id=chunk.chunk_id,
                        document_id=chunk.document_id,
                        document_title=entry.document_title,  # type: ignore[union-attr]
                        version_id=chunk.version_id,
                        version_label=entry.version_label,  # type: ignore[union-attr]
                        section=chunk.section,
                        page_start=chunk.page_start,
                        page_end=chunk.page_end,
                        quote=display_quote(quote),
                    )
                )
        except Exception as error:  # Catalog adapter failure after generation.
            logger.warning("answer_catalog_error error=%s", type(error).__name__)
            raise _Unavailable("catalog") from None
        if stale:
            raise _Abstention("stale_source", usage)
        return AnswerResult(
            "answered",
            state["candidate"].answer,
            citations=tuple(citations),
            generation_attempted=True,
            usage=usage,
        )

    async def query(self, query: AnswerQuery) -> AnswerResult:
        """Answer with verified citations, abstain with a reason, or be unavailable."""
        if not isinstance(query, AnswerQuery):
            raise TypeError("query must be AnswerQuery")
        trace = _Trace(self._timer())
        small_talk = (
            self._conversation_small_talk if query.history else self._small_talk
        )
        if (
            self._small_talk is not None
            and small_talk is not None
            and small_talk(query.question)
        ):
            result = self._abstain("small_talk")
            self._log_metrics(result, trace)
            return result
        if self._retrieval is None or self._chain is None or self._catalog is None:
            return self._unavailable("unconfigured")
        result = await self._answer(query, trace)
        diagnostics = self._log_metrics(result, trace)
        # History-derived retrieval text (follow-up rewrite/concat) never
        # leaves the worker: the API must not store it.
        if not query.history and trace.retrieval_question not in (
            None,
            query.question,
        ):
            diagnostics = replace(
                diagnostics, retrieval_question=trace.retrieval_question
            )
        return replace(result, diagnostics=diagnostics)

    async def _answer(self, query: AnswerQuery, trace: _Trace) -> AnswerResult:
        """Run retrieval, then the generation/validation chain."""
        trace.deadline = asyncio.get_running_loop().time() + self._expansion_deadline
        if self._broad(query):
            retrieval = await self._broad_retrieval(query, trace)
        elif self._fomento(query):
            retrieval = await self._broad_retrieval(
                query, trace, (FOMENTO_FAMILY_QUERY,)
            )
        elif self._expands(query):
            retrieval = await self._expanded_retrieval(query, trace)
        elif self._weak_min > 0 and self._standalone_rewrite(query):
            retrieval = await self._weak_retrieval(query, trace)
        else:
            question = await self._retrieval_question(query, trace)
            trace.retrieval_question = question
            # Retrieval starts when the (optional) follow-up rewrite ends.
            trace.retrieval_started = trace.rewrite_ended or trace.started
            retrieval = await self._retrieve(question)
        trace.retrieved = self._timer()
        if retrieval.status == "unavailable":
            return self._unavailable("retrieval")
        if retrieval.status != "evidence_found" or not retrieval.evidence:
            return self._abstain("no_evidence")
        if self._min_relevance is not None:
            if retrieval.relevance is None:
                trace.threshold = "unscored"
            elif retrieval.relevance < self._min_relevance:
                trace.threshold = "below"
                return self._abstain("no_evidence")
            else:
                trace.threshold = "pass"
        evidence = diversify(
            retrieval.evidence,
            limit=self._evidence_limit,
            question=f"{query.question} {trace.retrieval_question or ''}",
            today=self._clock(),
            max_per_version=self._max_per_version,
        )
        fitted = self._fit(query, evidence)
        if fitted is None:
            return self._unavailable("input_budget")
        content, sources = fitted
        trace.sources = len(sources)
        trace.chain_started = self._timer()
        try:
            return await self._chain.ainvoke(  # type: ignore[union-attr]
                {"content": content, "sources": sources, "trace": trace}
            )
        except _Abstention as signal:
            return self._abstain(signal.reason, signal.usage)
        except _Unavailable as signal:
            return self._unavailable(signal.phase, True)
        except GenerationError as error:
            logger.warning("answer_generation_error code=%s", error.code)
            return self._unavailable("generation", error.request_attempted)
        except Exception as error:  # Unknown chat model adapters; fail closed.
            logger.warning("answer_generation_error error=%s", type(error).__name__)
            return self._unavailable("generation", True)

    def _log_metrics(self, result: AnswerResult, trace: _Trace) -> AnswerDiagnostics:
        """Log outcome, phase latencies and token counts; never request content.

        Returns the same numbers as ``AnswerDiagnostics`` (without the
        retrieval question) for the HTTP headers.
        """
        end = self._timer()
        usage = trace.usage or TokenUsage()
        diagnostics = AnswerDiagnostics(
            rewrite_ms=_duration(trace.rewrite_started, trace.rewrite_ended),
            retrieval_ms=_duration(trace.retrieval_started, trace.retrieved),
            generation_ms=_duration(trace.chain_started, trace.generated or end),
            validation_ms=_duration(trace.generated, end),
            total_tokens=_sum_tokens(trace.usage, trace.rewrite_usage),
        )
        logger.info(
            "answer_metrics status=%s reason=%s sources=%d retrieval_ms=%s "
            "generation_ms=%s validation_ms=%s prompt_tokens=%s "
            "completion_tokens=%s total_tokens=%s followup_strategy=%s "
            "followup_used=%s followup_fallback=%s rewrite_ms=%s rewrite_tokens=%s "
            "threshold=%s below_threshold=%s dropped_citations=%d "
            "retrieval_fused=%s",
            result.status,
            result.reason or "-",
            trace.sources,
            _ms(diagnostics.retrieval_ms),
            _ms(diagnostics.generation_ms),
            _ms(diagnostics.validation_ms),
            _count(usage.prompt_tokens),
            _count(usage.completion_tokens),
            _count(usage.total_tokens),
            self._strategy,
            trace.followup_used,
            str(trace.followup_fallback).lower(),
            _ms(diagnostics.rewrite_ms),
            _count(trace.rewrite_usage.total_tokens if trace.rewrite_usage else None),
            trace.threshold,
            str(trace.threshold == "below").lower(),
            trace.dropped_citations,
            str(trace.fused).lower(),
        )
        return diagnostics
