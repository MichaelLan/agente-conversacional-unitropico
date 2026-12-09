import re
from pathlib import Path

import pytest

from unitropico_api.infra import (
    d1_analytics,
    d1_eval,
    d1_faq,
    d1_interactions,
    d1_sources,
)

QUERIES = Path(__file__).resolve().parents[3] / "infra" / "d1" / "queries.sql"
PAIRS = [
    (d1_interactions, "INSERT_INTERACTION", "insert_interaction"),
    (d1_interactions, "UPSERT_FEEDBACK", "upsert_feedback"),
    (d1_faq, "FAQ_APPROVED", "faq_approved"),
    (d1_faq, "FAQ_LIST", "faq_list"),
    (d1_faq, "FAQ_BY_ID", "faq_by_id"),
    (d1_faq, "FAQ_ALIASES", "faq_aliases"),
    (d1_faq, "FAQ_INSERT_MANUAL", "faq_insert_manual"),
    (d1_faq, "FAQ_UPDATE", "faq_update"),
    (d1_faq, "FAQ_DELETE_MANUAL", "faq_delete_manual"),
    (d1_faq, "FAQ_MERGE_SIGNATURE", "faq_merge_signature"),
    (d1_faq, "FAQ_MERGE_ALIASES", "faq_merge_aliases"),
    (d1_faq, "FAQ_HIDE", "faq_hide"),
    (d1_faq, "FAQ_GROUPS_WINDOW", "faq_groups_window"),
    (d1_faq, "FAQ_GROUP_CLIENTS", "faq_group_clients"),
    (d1_faq, "FAQ_GROUP_EXAMPLES", "faq_group_examples"),
    (d1_faq, "FAQ_GROUP_VOTES", "faq_group_votes"),
    (d1_faq, "FAQ_CLICKS", "faq_clicks"),
    (d1_faq, "FAQ_UPDATE_STATS", "faq_update_stats"),
    (d1_faq, "FAQ_INSERT_AUTO", "faq_insert_auto"),
    (d1_faq, "FAQ_INSERT_CRON_ALIAS", "faq_insert_cron_alias"),
    (d1_faq, "PURGE_FEEDBACK_CHUNK", "purge_feedback_chunk"),
    (d1_faq, "PURGE_INTERACTIONS_CHUNK", "purge_interactions_chunk"),
    (d1_faq, "PURGE_ORPHAN_FEEDBACK", "purge_orphan_feedback"),
    (d1_faq, "PURGE_RUNS", "purge_maintenance_runs"),
    (d1_faq, "RUN_EXPIRE_STALE", "run_expire_stale"),
    (d1_faq, "RUN_START", "run_start"),
    (d1_faq, "RUN_FINISH", "run_finish"),
    (d1_faq, "RUN_BY_ID", "run_by_id"),
    (d1_faq, "RUN_LAST", "run_last"),
    (d1_analytics, "ANALYTICS_TOTALS", "analytics_totals"),
    (d1_analytics, "ANALYTICS_FEEDBACK", "analytics_feedback"),
    (d1_analytics, "ANALYTICS_DAILY", "analytics_daily"),
    (d1_analytics, "ANALYTICS_REASONS", "analytics_reasons"),
    (d1_analytics, "TOP_DOCUMENTS", "top_documents"),
    (d1_analytics, "LATENCY_PERCENTILE", "latency_percentile"),
    (d1_analytics, "QUESTION_GROUPS", "question_groups"),
    (d1_analytics, "QUESTION_GROUPS_TOTAL", "question_groups_total"),
    (d1_analytics, "QUESTION_GROUP_EXAMPLES", "question_group_examples"),
    (d1_analytics, "QUESTION_GROUP_REASONS", "question_group_reasons"),
    (d1_analytics, "QUESTION_GROUP_FAQ", "question_group_faq"),
    (d1_analytics, "INTERACTIONS_PAGE", "interactions_page"),
    (d1_analytics, "DELETE_FEEDBACK", "delete_interaction_feedback"),
    (d1_analytics, "DELETE_INTERACTION", "delete_interaction"),
    (d1_sources, "PUBLISHED_SOURCE", "published_source"),
    (d1_eval, "EVAL_DOCUMENT_UPSERT", "eval_document_upsert"),
    (d1_eval, "EVAL_DOCUMENTS_ALL", "eval_documents_all"),
    (d1_eval, "EVAL_ITEMS_BRIEF", "eval_items_brief"),
    (d1_eval, "EVAL_ITEM_UPSERT", "eval_item_upsert"),
    (d1_eval, "EVAL_ITEMS_ALL", "eval_items_all"),
    (d1_eval, "EVAL_ITEM_BY_ID", "eval_item_by_id"),
    (d1_eval, "EVAL_REVIEW_UPSERT", "eval_review_upsert"),
    (d1_eval, "EVAL_ITEM_DELETE", "eval_item_delete"),
    (d1_eval, "EVAL_REVIEW_DELETE", "eval_review_delete"),
]


def canonical(name: str) -> str:
    """Statement of a `-- name:` block, comments dropped, whitespace collapsed."""
    block = QUERIES.read_text().split(f"-- name: {name}\n", 1)[1]
    block = block.split("-- name:", 1)[0]
    lines = [line for line in block.splitlines() if not line.startswith("--")]
    return " ".join(" ".join(lines).split()).rstrip(";")


@pytest.mark.parametrize(("module", "constant", "name"), PAIRS)
def test_usage_statements_match_canonical_queries(module, constant, name):
    """The usage adapters run exactly the SQL of infra/d1/queries.sql."""
    assert " ".join(getattr(module, constant).split()) == canonical(name)


def test_every_usage_statement_is_listed():
    """No upper-case SQL constant of the usage adapters escapes the check."""
    listed = {(module.__name__, constant) for module, constant, _ in PAIRS}
    for module in (d1_interactions, d1_faq, d1_analytics, d1_sources, d1_eval):
        for name, value in vars(module).items():
            if re.fullmatch(r"[A-Z][A-Z_]*", name) and isinstance(value, str):
                if re.match(r"\s*(SELECT|INSERT|UPDATE|DELETE)\b", value):
                    assert (module.__name__, name) in listed or name == "D1_PING"
