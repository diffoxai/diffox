from diffox.llm.schemas import FINDING_LIST_SCHEMA


def _props(schema):
    return schema["properties"]["findings"]["items"]["properties"]


def test_every_free_text_field_declares_a_maxLength():
    """Derived from the schema itself, not listed by hand: a field added later
    fails here instead of shipping unbounded."""
    for name, prop in _props(FINDING_LIST_SCHEMA).items():
        types = prop["type"] if isinstance(prop["type"], list) else [prop["type"]]
        if "string" not in types or "enum" in prop:
            continue
        assert "maxLength" in prop, f"{name} is unbounded"
