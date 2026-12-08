from fakes import MIGRATIONS_DIR, migration_files

from unitropico_ingestion.services.embedding_input import (
    MAX_FIELD_CHARS,
    EmbeddingContext,
    embedding_input,
    embedding_prefix,
    inputs_digest,
)

CONTEXT = EmbeddingContext(
    title="Convocatoria Pública Apoyo de Alimentación",
    version_label="2026-1",
    document_type="convocatoria",
)


def test_full_prefix_and_raw_text_after_blank_line():
    """Title (label), type and section precede the untouched chunk text."""
    text = "El valor del apoyo es de $150.000 mensuales."
    result = embedding_input(text, "CAPÍTULO II > ARTÍCULO 9. VALOR", CONTEXT)
    assert result == (
        "Documento: Convocatoria Pública Apoyo de Alimentación (2026-1). "
        "Tipo: convocatoria. Sección: CAPÍTULO II > ARTÍCULO 9. VALOR.\n\n" + text
    )


def test_missing_fields_are_omitted():
    """No label, no section, no type: only what is known is rendered."""
    context = EmbeddingContext(title="Política de Bienestar")
    assert embedding_prefix(context, None) == "Documento: Política de Bienestar."
    assert embedding_prefix(EmbeddingContext(), "ARTÍCULO 1.") == "Sección: ARTÍCULO 1."
    assert embedding_input("texto", None, EmbeddingContext()) == "texto"


def test_from_mapping_normalizes_and_bounds_fields():
    """Whitespace collapses, blanks become None, long values are truncated."""
    context = EmbeddingContext.from_mapping(
        {"title": "  Reglamento\n de  becas ", "version_label": " ", "x": 1}
    )
    assert context == EmbeddingContext(title="Reglamento de becas")
    long = EmbeddingContext.from_mapping({"title": "a" * 1000})
    assert long.title is not None and len(long.title) == MAX_FIELD_CHARS
    assert EmbeddingContext.from_mapping(CONTEXT.as_dict()) == CONTEXT


def test_inputs_digest_is_order_and_boundary_sensitive():
    """The digest distinguishes order and how text is split between inputs."""
    assert inputs_digest(["a", "b"]) != inputs_digest(["b", "a"])
    assert inputs_digest(["ab", "c"]) != inputs_digest(["a", "bc"])
    assert inputs_digest(["a"]) == inputs_digest(["a"])


def test_fake_d1_applies_every_migration_in_order():
    """The fake loads all infra/d1/migrations/*.sql sorted, starting at 0001."""
    files = migration_files()
    assert files[0].name == "0001_initial.sql"
    assert files == sorted(MIGRATIONS_DIR.glob("*.sql"))
