"""Unit tests for YAML, TOML, CSV/TSV, and XML/SVG format adapters."""

from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET

import pytest
import yaml

from bug_bonsai.algorithms import detect_strategy
from bug_bonsai.algorithms.formats import (
    hdd_xml,
    shrink_csv,
    shrink_toml,
    shrink_xml,
    shrink_yaml,
)
from bug_bonsai.models import Outcome
from bug_bonsai.oracle import CallableOracle

try:
    import tomllib  # type: ignore[import-not-found]
except ImportError:
    import tomli as tomllib  # type: ignore[import-not-found, no-redef]


def test_detect_strategy_for_new_extensions() -> None:
    assert detect_strategy("config.yaml") == ("hdd_yaml", "yaml")
    assert detect_strategy("config.YML") == ("hdd_yaml", "yaml")
    assert detect_strategy("pyproject.toml") == ("hdd_toml", "toml")
    assert detect_strategy("data.csv") == ("hdd_csv", "csv")
    assert detect_strategy("data.tsv") == ("hdd_csv", "tsv")
    assert detect_strategy("page.html") == ("hdd_html", "html")
    assert detect_strategy("doc.xml") == ("hdd_xml", "xml")
    assert detect_strategy("icon.svg") == ("hdd_xml", "xml")
    assert detect_strategy("nb.ipynb") == ("hdd_json", "json")
    assert detect_strategy("trace.har") == ("hdd_json", "json")


def test_shrink_yaml_minimizes_nested_mapping() -> None:
    source = """\
app: demo
retries: 3
services:
  - name: api
    timeout: 30
  - name: billing
    tax: -0.05
    region: us-east-1
"""

    def predicate(text: str) -> Outcome:
        data = yaml.safe_load(text)
        if not isinstance(data, dict):
            return Outcome.PASS
        for svc in data.get("services", []):
            if isinstance(svc, dict) and isinstance(svc.get("tax"), (int, float)) and svc["tax"] < 0:
                return Outcome.FAIL
        return Outcome.PASS

    result = shrink_yaml(source, CallableOracle(predicate))
    parsed = yaml.safe_load(result.minimized_input)

    assert result.strategy == "hdd_yaml"
    assert parsed == {"services": [{"tax": -0.05}]}


def test_shrink_yaml_rejects_invalid_yaml() -> None:
    with pytest.raises(ValueError, match="not valid YAML"):
        shrink_yaml("a: [unclosed", CallableOracle(lambda _: Outcome.FAIL))


def test_shrink_toml_minimizes_nested_tables() -> None:
    source = """\
title = "demo"
debug = false

[database]
host = "localhost"
port = -1
pool = 10

[logging]
level = "INFO"
"""

    def predicate(text: str) -> Outcome:
        data = tomllib.loads(text)
        db = data.get("database", {})
        if isinstance(db, dict) and isinstance(db.get("port"), int) and db["port"] < 0:
            return Outcome.FAIL
        return Outcome.PASS

    result = shrink_toml(source, CallableOracle(predicate))
    parsed = tomllib.loads(result.minimized_input)

    assert result.strategy == "hdd_toml"
    assert parsed == {"database": {"port": -1}}


def test_shrink_toml_handles_bool_and_array_of_tables() -> None:
    source = """\
enabled = true
retries = 5

[[workers]]
name = "ok"
weight = 1

[[workers]]
name = "bad"
weight = -9
"""

    def predicate(text: str) -> Outcome:
        data = tomllib.loads(text)
        for worker in data.get("workers", []):
            if isinstance(worker, dict) and isinstance(worker.get("weight"), int) and worker["weight"] < 0:
                return Outcome.FAIL
        return Outcome.PASS

    result = shrink_toml(source, CallableOracle(predicate))
    parsed = tomllib.loads(result.minimized_input)

    assert parsed == {"workers": [{"weight": -9}]}


def test_shrink_csv_drops_irrelevant_rows_and_columns() -> None:
    source = (
        "id,name,region,amount,notes\n"
        "1,alice,us,10,ok\n"
        "2,bob,eu,-50,bad\n"
        "3,carol,ap,25,ok\n"
    )

    def predicate(text: str) -> Outcome:
        for row in csv.DictReader(io.StringIO(text)):
            val = row.get("amount")
            if val is not None:
                try:
                    if int(val) < 0:
                        return Outcome.FAIL
                except ValueError:
                    return Outcome.UNRESOLVED
        return Outcome.PASS

    result = shrink_csv(source, CallableOracle(predicate), mode="csv")

    assert result.strategy == "hdd_csv"
    assert result.minimized_input == "amount\n-50\n"


def test_shrink_tsv_drops_rows_and_columns() -> None:
    source = "a\tb\tc\n1\t2\t3\n4\tBOOM\t6\n7\t8\t9\n"

    result = shrink_csv(
        source,
        CallableOracle(lambda t: Outcome.FAIL if "BOOM" in t else Outcome.PASS),
        mode="tsv",
    )

    assert result.minimized_input == "BOOM\n"


def test_shrink_xml_prunes_subtrees_hoists_and_trims_attrs() -> None:
    source = """\
<root version="1" lang="en">
  <meta><author>alice</author></meta>
  <container id="wrap">
    <item status="ok">a</item>
    <item status="bad" extra="unused">b</item>
    <item status="ok">c</item>
  </container>
</root>
"""

    def predicate(text: str) -> Outcome:
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            return Outcome.UNRESOLVED
        for elem in root.iter():
            if elem.attrib.get("status") == "bad":
                return Outcome.FAIL
        return Outcome.PASS

    result = shrink_xml(source, CallableOracle(predicate), mode="xml")
    parsed = ET.fromstring(result.minimized_input)

    assert result.strategy == "hdd_xml"
    assert "meta" not in result.minimized_input
    assert "container" not in result.minimized_input
    assert "extra" not in result.minimized_input
    assert "version" not in result.minimized_input
    assert any(e.attrib == {"status": "bad"} for e in parsed.iter())


def test_hdd_xml_preserves_default_svg_namespace_without_ns0() -> None:
    source = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="100">'
        '<rect id="ok" />'
        '<path id="crash" d="M0 0" />'
        "</svg>"
    )

    minimized = hdd_xml(
        source,
        lambda doc: Outcome.FAIL if 'id="crash"' in doc else Outcome.PASS,
    )

    assert "ns0:" not in minimized
    assert 'id="crash"' in minimized
    assert 'id="ok"' not in minimized
    assert 'width="100"' not in minimized
