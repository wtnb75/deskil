"""`deskil solo schema`: the JSON Schema of .solo/config.toml, built from the constants."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "shared" / "flow" / "solo.schema.json"
sys.path.insert(0, str(ROOT / "shared" / "flow"))

import solo_config
import solo_security
import solo_skills


def run_schema(cwd, seed="0"):
    env = {**os.environ, "PYTHONHASHSEED": seed}
    return subprocess.run(
        [sys.executable, str(ROOT / "shared" / "flow" / "solo.py"), "schema"],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


@pytest.fixture(scope="module")
def schema():
    return solo_config.config_schema()


def section(schema, name):
    return schema["properties"][name]


def test_command_prints_draft_07_json_without_a_config(tmp_path, schema):
    printed = json.loads(run_schema(tmp_path))
    assert printed["$schema"] == "http://json-schema.org/draft-07/schema#"
    assert printed == schema


def test_output_does_not_depend_on_the_hash_seed(tmp_path):
    assert run_schema(tmp_path, "1") == run_schema(tmp_path, "2")


def test_committed_schema_matches_the_command(tmp_path):
    assert SCHEMA_PATH.read_text(encoding="utf-8") == run_schema(tmp_path), (
        "regenerate: python3 shared/flow/solo.py schema > shared/flow/solo.schema.json"
    )


def test_sections_and_fixed_keys_match_the_checker(schema):
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]) == set(solo_config.KNOWN_KEYS)
    for name, keys in solo_config.KNOWN_KEYS.items():
        table = section(schema, name)
        assert table["type"] == "object", name
        if keys:
            assert set(table["properties"]) == keys, name
            assert table["additionalProperties"] is False, name


def test_loop_keys_follow_the_constants(schema):
    props = section(schema, "loop")["properties"]
    types = {bool: "boolean", int: "integer", str: "string"}
    for key, default in solo_config.LOOP_DEFAULTS.items():
        assert props[key]["type"] == types[type(default)], key
        assert props[key]["default"] == default, key
    for key, prop in props.items():
        bounds = solo_config.LOOP_INT_RANGES.get(key)
        if bounds:
            assert (prop["minimum"], prop["maximum"]) == bounds, key
        else:
            assert "minimum" not in prop and "maximum" not in prop, key
    assert props["require_ci"]["enum"] == list(solo_config.REQUIRE_CI_VALUES)
    assert props["merge"]["enum"] == list(solo_config.MERGE_VALUES)
    assert props["allow_merge_override"]["type"] == "boolean"
    assert props["allow_merge_override"]["default"] is False
    assert props["max_cost_usd"]["type"] == "number"
    assert props["max_cost_usd"]["exclusiveMinimum"] == 0


def assert_command(prop):
    text, table = prop["oneOf"]
    assert text["type"] == "string"
    assert table["type"] == "object"
    assert set(table["properties"]) == {"run", "image"}
    assert table["required"] == ["run"]
    assert table["additionalProperties"] is False


def test_commands_are_a_string_or_a_table(schema):
    props = section(schema, "commands")["properties"]
    assert set(props) == set(solo_config.COMMAND_NAMES)
    for prop in props.values():
        assert_command(prop)


def test_modules(schema):
    table = section(schema, "modules")
    assert table["propertyNames"]["pattern"] == (
        f"^{solo_config.MODULE_NAME_RE.pattern}$"
    )
    mod = table["additionalProperties"]
    assert set(mod["properties"]) == solo_config.MODULE_KEYS
    assert mod["required"] == ["path"]
    assert mod["additionalProperties"] is False
    for name in solo_config.MODULE_COMMAND_NAMES:
        assert_command(mod["properties"][name])


def test_categories_names_is_a_non_empty_list(schema):
    names = section(schema, "categories")["properties"]["names"]
    assert names["type"] == "array"
    assert names["minItems"] == 1
    assert names["uniqueItems"] is True
    assert names["default"] == list(solo_config.DEFAULT_CATEGORIES)


def test_skill_states_take_only_override_keys(schema):
    state = section(schema, "skills")["additionalProperties"]["additionalProperties"]
    assert set(state["properties"]) == set(solo_skills.OVERRIDE_KEYS)
    assert state["additionalProperties"] is False
    visits = state["properties"]["max_visits"]
    assert (visits["minimum"], visits["maximum"]) == solo_skills.MAX_VISITS_RANGE


def test_security_patterns(schema):
    patterns = section(schema, "security")["properties"]["patterns"]
    lang = patterns["additionalProperties"]
    assert "propertyNames" in patterns
    assert set(lang["properties"]) == solo_security.PATTERN_KEYS
    assert lang["additionalProperties"] is False


def test_every_key_has_a_description(schema):
    def walk(node, where):
        for key, prop in node.get("properties", {}).items():
            assert prop.get("description"), f"{where}.{key}"
            walk(prop, f"{where}.{key}")
        if isinstance(node.get("additionalProperties"), dict):
            walk(node["additionalProperties"], f"{where}.*")

    walk(schema, "config")


def test_merge_method_lists_the_three_methods(schema):
    props = section(schema, "loop")["properties"]
    assert props["merge_method"]["enum"] == ["squash", "merge", "rebase"]
