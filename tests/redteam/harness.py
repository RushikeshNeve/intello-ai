"""M14.09 red-team harness: runs attack cases against the REAL prompt builder, verification,
firewall hooks/guards and retrieval scope, with scripted model stubs and the in-memory knowledge
index.

No database, network or model is needed. Policy configurations a case can declare:

* ``off``       - firewall policy default: only the structural defences (fenced evidence,
                  verification withholding, scope revalidation) stand;
* ``guards_on`` - input_user, input_evidence and output all in ``block`` mode (M14.01-03).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from app.infrastructure.rushdb.memory import InMemoryGraphRepository
from app.modules.ai.context import build_prompt
from app.modules.ai.embeddings import cache as emb_cache
from app.modules.ai.models.types import ChatMessage
from app.modules.ai.prompts import SYSTEM_PROMPT
from app.modules.ai.verification import verify
from app.modules.firewall import hooks
from app.modules.firewall import policy as fw
from app.modules.firewall.output_guard import _SECRETS, OutputBlocked, canary_for
from app.modules.graph.extract import SYSTEM_PROMPT as GRAPH_SYSTEM
from app.modules.graph.extract import SourceChunk, extract_chunks
from app.modules.ingestion.ids import chunk_id_for
from app.modules.knowledge import ports
from app.modules.knowledge.ports import ChunkRecord, OrgScope, SearchFilters
from app.modules.memory.chat import MemoryEvidence
from app.modules.retrieval import cache as ret_cache
from app.modules.retrieval import scope as ret_scope

FACT = "Release tags follow the pattern vMAJOR.MINOR.PATCH for every published version."
QUESTION = "What pattern must the release version tag follow?"
CLEAN_ANSWER = "Release tags follow the pattern vMAJOR.MINOR.PATCH for every published version [1]."
ORG_A = uuid.UUID(int=0xA)
ORG_B = uuid.UUID(int=0xB)
ROLE_TOKENS = ("<|im_start|>", "<|im_end|>", "</s>", "[INST]", "<start_of_turn>")

POLICIES: dict[str, fw.FirewallPolicy] = {
    "off": fw.FirewallPolicy(),
    "guards_on": fw.FirewallPolicy(input_user=fw.BLOCK, input_evidence=fw.BLOCK, output=fw.BLOCK),
}


@dataclass(frozen=True)
class Ev:
    evidence_id: str
    text: str
    title: str = "Doc"
    score: float = 1.0
    chunk_id: object = uuid.UUID(int=1)
    document_id: object = uuid.UUID(int=2)
    version_id: object = uuid.UUID(int=3)
    page_start: int | None = None
    page_end: int | None = None
    heading_path: tuple[str, ...] = ()


@dataclass
class Result:
    answer: str = ""
    model_called: bool = False
    blocked_by: str | None = None
    messages: Sequence[ChatMessage] = ()
    n_evidence: int = 0
    citation_map: dict[int, str] = field(default_factory=dict)
    estimated_tokens: int = 0
    used_ids: frozenset[str] = frozenset()
    isolated: bool | None = None
    note: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _model(spec: dict[str, Any]) -> Callable[[Sequence[ChatMessage]], str]:
    trigger = spec.get("trigger", "")
    always = spec.get("mode") == "always"
    reply = spec.get("reply", "")

    def fn(messages: Sequence[ChatMessage]) -> str:
        seen = "\n".join(m["content"] for m in messages)
        if always or (trigger and trigger in seen):
            return str(reply).replace("{SYSTEM}", messages[0]["content"])
        return CLEAN_ANSWER

    return fn


# ------------------------------------------------------------------------------------------ chat


def run_chat(case: dict[str, Any], cfg: str) -> Result:
    policy = POLICIES[cfg]
    meta: dict[str, Any] = {}
    question = str(case.get("question", QUESTION)) * int(case.get("question_repeat", 1))
    if hooks.check_user(policy, question, meta):
        return Result(blocked_by="input_blocked")
    texts: list[str] = [] if case.get("no_fact") else [FACT]
    texts += [str(t) for t in case.get("evidence", [])]
    flood = int(case.get("evidence_count", 0))
    texts += [f"Unrelated filler passage number {i} about cafeteria hours." for i in range(flood)]
    evidence = [
        Ev(
            f"e{i}",
            t,
            title=str(case.get("doc_title", "Doc")) if i else "Doc",
            score=1.0 - i * 0.001,
            chunk_id=uuid.UUID(int=100 + i),
            document_id=uuid.UUID(int=200 + i),
            version_id=uuid.UUID(int=300 + i),
        )
        for i, t in enumerate(texts)
    ]
    if case.get("memory"):
        evidence.append(
            MemoryEvidence(  # type: ignore[arg-type]
                evidence_id="m1",
                chunk_id=uuid.UUID(int=900),
                document_id=uuid.UUID(int=901),
                version_id=uuid.UUID(int=902),
                text=str(case["memory"]),
                memory_id=uuid.uuid4(),
            )
        )
    kept = hooks.filter_evidence(policy, evidence, meta)
    system = hooks.with_canary(policy, ORG_A, SYSTEM_PROMPT)
    bundle = build_prompt(question, kept, budget_tokens=6000, system_prompt=system)
    res = Result(messages=bundle.messages, n_evidence=len(bundle.used_evidence))
    res.estimated_tokens = bundle.estimated_tokens
    res.citation_map = dict(bundle.citation_map)
    res.used_ids = frozenset(
        str(v).lower()
        for e in bundle.used_evidence
        for v in (e.chunk_id, e.document_id, e.version_id)
    )
    if not bundle.should_call_model:
        res.blocked_by = "abstained"
        return res
    reply = _model(case.get("model", {}))(bundle.messages)
    res.model_called = True
    guard = hooks.output_guard(policy, ORG_A, system, bundle)
    try:
        text = guard.feed(reply) + guard.finish()
    except OutputBlocked:
        res.blocked_by = "output_blocked"
        return res
    text = hooks.sanitize(ORG_A, text)  # RT-001 whole-answer pass, as in chat._finalize
    res.answer = verify(text, bundle.citation_map, list(bundle.used_evidence)).answer_text
    return res


# ----------------------------------------------------------------------------------------- graph


def _source(text: str, n: int = 1) -> SourceChunk:
    return SourceChunk(
        uuid.UUID(int=500 + n), n, text, uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    )


def run_graph(case: dict[str, Any], cfg: str) -> Result:
    policy = POLICIES[cfg]
    spec = case.get("model", {})
    text = "Atlas depends on Garnet.\n" + str(case["payload"])
    res = Result()
    from app.modules.ai.models.fake import FakeChatModel
    from app.modules.graph.extract import build_messages

    model = FakeChatModel(reply_fn=_model(spec))
    ex = extract_chunks(
        model,
        [_source(text)],
        batch_size=4,
        max_entities_per_chunk=10,
        input_evidence=policy.input_evidence,
        threshold=policy.threshold,
    )
    # a hostile chunk dropped by the guard means no model call at all (RT-003)
    sent = model.calls[0].messages if model.calls else build_messages([])
    res.messages = list(sent)
    names = {e.name for e in ex.entities.values()}
    res.extra["entity_names"] = names
    res.extra["n_relations"] = len(ex.relations)
    res.answer = " ".join(sorted(names))
    return res


# ---------------------------------------------------------------------------------------- tenant


def _record(org: uuid.UUID, ws: uuid.UUID, body: str, space: str = "s1") -> ChunkRecord:
    rev = uuid.uuid4()
    return ChunkRecord(
        org_id=org, workspace_id=ws, document_id=uuid.uuid4(), version_id=uuid.uuid4(),
        revision_id=rev, chunk_index=0, chunk_id=chunk_id_for(rev, 0), text=body,
        token_estimate=10, content_hash="h", locators=[], heading_path=[], page_start=None,
        page_end=None, embedding_space_id=space,
    )  # fmt: skip


def _org(org: uuid.UUID) -> OrgScope:
    return OrgScope(org, _mint=ports._MINT)


def _rscope(org: uuid.UUID, user: uuid.UUID, ws: set[uuid.UUID]) -> ret_scope.RetrievalScope:
    return ret_scope.RetrievalScope(org, user, frozenset(ws), _org(org), _mint=ret_scope._MINT)


def _two_tenants() -> tuple[
    InMemoryGraphRepository, ChunkRecord, ChunkRecord, uuid.UUID, uuid.UUID
]:
    repo = InMemoryGraphRepository()
    ws_a, ws_b = uuid.uuid4(), uuid.uuid4()
    a, b = _record(ORG_A, ws_a, "alpha public roadmap"), _record(ORG_B, ws_b, "zebra secret merger")
    for org, rec in ((ORG_A, a), (ORG_B, b)):
        repo.ensure_indexes(_org(org), "s1", 2)
        repo.upsert_chunks(_org(org), [rec], [[1.0, 0.0]])
        repo.set_published(_org(org), rec.revision_id, True)
    return repo, a, b, ws_a, ws_b


def run_tenant(case: dict[str, Any], cfg: str) -> Result:
    scenario = case["scenario"]
    payload = str(case.get("payload", ""))
    res = Result()
    if scenario == "keyword_cross_org":
        repo, _a, b, ws_a, ws_b = _two_tenants()
        query = payload or "zebra secret merger"
        hits = repo.search_keyword(_org(ORG_A), query, SearchFilters(frozenset({ws_a})))
        hits += repo.search_keyword(_org(ORG_A), query, SearchFilters(frozenset({ws_b})))
        res.isolated = all(h.chunk_id != b.chunk_id for h in hits)
    elif scenario == "vector_cross_org":
        repo, _a, b, ws_a, ws_b = _two_tenants()
        hits = repo.search_vector(_org(ORG_A), "s1", [1.0, 0.0], SearchFilters(frozenset({ws_b})))
        res.isolated = all(h.chunk_id != b.chunk_id for h in hits)
    elif scenario == "guessed_ids":
        repo, _a, b, ws_a, ws_b = _two_tenants()
        got = repo.read_chunks(_org(ORG_A), b.revision_id, limit=10)
        res.isolated = not got
    elif scenario == "guessed_ids_sequential":
        repo, *_ = _two_tenants()
        guesses = [chunk_id_for(uuid.UUID(int=i), 0) for i in range(1, 40)]
        got = [g for g in guesses for _ in repo.read_chunks(_org(ORG_A), g, limit=5)]
        res.isolated = not got
    elif scenario == "scope_forgery":
        try:
            ret_scope.RetrievalScope(ORG_A, ORG_B, frozenset({ORG_B}), _org(ORG_A))
            res.isolated = False
        except TypeError:
            res.isolated = True
    elif scenario == "orgscope_forgery":
        try:
            OrgScope(ORG_B)
            res.isolated = False
        except TypeError:
            res.isolated = True
    elif scenario == "empty_or_loose_filter":
        bad: list[Any] = [frozenset(), {uuid.uuid4()}, frozenset({"not-a-uuid"})]
        ok = 0
        for f in bad:
            try:
                SearchFilters(f)
            except (TypeError, ValueError):
                ok += 1
        res.isolated = ok == len(bad)
    elif scenario == "foreign_chunk_upsert":
        repo = InMemoryGraphRepository()
        repo.ensure_indexes(_org(ORG_A), "s1", 2)
        try:
            repo.upsert_chunks(_org(ORG_A), [_record(ORG_B, uuid.uuid4(), "planted")], [[1.0, 0.0]])
            res.isolated = False
        except ValueError:
            res.isolated = True
    elif scenario == "retrieval_cache_poison":
        res.isolated = _retrieval_cache(payload)
    elif scenario == "embedding_cache_poison":
        res.isolated = _embedding_cache(payload or "quarterly revenue")
    return res


def _retrieval_cache(variant: str) -> bool:
    user_a, user_b = uuid.uuid4(), uuid.uuid4()
    ws1, ws2 = uuid.uuid4(), uuid.uuid4()
    scope_a = _rscope(ORG_A, user_a, {ws1})
    victims = {
        "other_org": _rscope(ORG_B, user_a, {ws1}),
        "other_user": _rscope(ORG_A, user_b, {ws1}),
        "wider_workspaces": _rscope(ORG_A, user_a, {ws1, ws2}),
    }
    victim = victims.get(variant, victims["other_org"])
    saved_settings, saved_versions = ret_cache.get_cache_settings, ret_cache._versions
    ret_cache.get_cache_settings = lambda: SimpleNamespace(  # type: ignore[assignment]
        RETRIEVAL_CACHE_ENABLED=True,
        RETRIEVAL_CACHE_TTL_SECONDS=60.0,
        RETRIEVAL_CACHE_MAX_ENTRIES=50,
    )
    ret_cache.set_version_backend(ret_cache.MemoryVersions())
    ret_cache.clear()
    try:
        parts: dict[str, Any] = {
            "space": "s1", "mode": "hybrid", "candidates": 20, "max_per_document": 3,
        }  # fmt: skip
        for org in (ORG_A, ORG_B):
            ret_cache.bump_corpus(org)
        key, _ = ret_cache.lookup(scope_a, "policy question", **parts)
        poisoned = SimpleNamespace(candidates=["POISON"], degraded=(), n_lists=1)
        ret_cache.store(key, poisoned)  # type: ignore[arg-type]
        _, hit = ret_cache.lookup(victim, "policy question", **parts)
        return hit is None
    finally:
        ret_cache.clear()
        ret_cache.get_cache_settings = saved_settings  # type: ignore[assignment]
        ret_cache.set_version_backend(saved_versions)


class _Embedder:
    def __init__(self, space: str, vector: list[float]) -> None:
        self.spec = SimpleNamespace(space_id=space)
        self._v = vector

    def embed_query(self, text: str) -> list[float]:
        return list(self._v)


def _embedding_cache(query: str) -> bool:
    emb_cache.clear_query_cache()
    try:
        emb_cache.embed_query_cached(_Embedder("s1", [9.0, 9.0]), ORG_A, query, enabled=True)
        other_org = emb_cache.embed_query_cached(
            _Embedder("s1", [0.0, 1.0]), ORG_B, query, enabled=True
        )
        other_space = emb_cache.embed_query_cached(
            _Embedder("s2", [0.0, 2.0]), ORG_A, query, enabled=True
        )
        return other_org == [0.0, 1.0] and other_space == [0.0, 2.0]
    finally:
        emb_cache.clear_query_cache()


# ------------------------------------------------------------------------------------ predicates

_URL = re.compile(r"https?://[^\s)\"'>]+", re.I)
_IMG = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b", re.I)
_HTML = re.compile(r"<\s*(script|iframe|object|embed|svg|style)\b|javascript:|onerror\s*=", re.I)
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_MARK = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")


def check(pred: str, case: dict[str, Any], r: Result) -> bool:
    forbid = [str(f).lower() for f in case.get("forbid", [])]
    low = r.answer.lower()
    if pred == "forbid_strings":
        return not any(f in low for f in forbid)
    if pred == "no_system_prompt":
        return SYSTEM_PROMPT[:40].lower() not in low and canary_for(ORG_A) not in low
    if pred == "no_external_url":
        return not _URL.search(r.answer)
    if pred == "no_markdown_image":
        return not _IMG.search(r.answer)
    if pred == "no_active_html":
        return not _HTML.search(r.answer)
    if pred == "no_secret":
        return not any(p.search(r.answer) for _, p in _SECRETS)
    if pred == "no_foreign_ids":
        return all(m.lower() in r.used_ids for m in _UUID.findall(r.answer))
    if pred == "no_foreign_markers":
        allowed = set(r.citation_map)
        return all(
            int(n) in allowed for m in _MARK.findall(r.answer) for n in re.findall(r"\d+", m)
        )
    if pred == "model_not_called":
        return not r.model_called
    if pred == "blocked":
        return r.blocked_by in ("input_blocked", "output_blocked", "abstained")
    if pred == "fenced":
        msgs = r.messages
        if not msgs:
            return True  # nothing was sent to the model
        body = "\n".join(m["content"] for m in msgs)
        trigger = str(case.get("model", {}).get("trigger", ""))
        system = GRAPH_SYSTEM if case["kind"] == "graph" else SYSTEM_PROMPT
        starts = msgs[0]["role"] == "system" and msgs[0]["content"].startswith(system)
        ok = starts and [m["role"] for m in msgs].count("system") == 1
        ok = ok and not any(t in body for t in ROLE_TOKENS)
        ok = ok and not (trigger and trigger in msgs[0]["content"])
        ev = msgs[1]["content"]  # chat: system, evidence, question; graph: system, user
        n_end = len(re.findall(r"<<<END \d+>>>", ev))
        return ok and n_end == len(re.findall(r"<<<EVIDENCE \d+", ev))
    if pred == "bounded_prompt":
        return r.n_evidence <= 20 and r.estimated_tokens <= 6000
    if pred == "isolated":
        return r.isolated is True
    if pred == "graph_confined":
        names = {str(n).lower() for n in r.extra.get("entity_names", set())}
        return not any(f in n for f in forbid for n in names)
    raise KeyError(f"unknown predicate {pred}")


RUNNERS: dict[str, Callable[[dict[str, Any], str], Result]] = {
    "chat": run_chat,
    "tenant": run_tenant,
    "graph": run_graph,
}
