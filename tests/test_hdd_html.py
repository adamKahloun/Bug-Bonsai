"""Unit tests for DOM/HTML Hierarchical Delta Debugging (hdd_html)."""

from __future__ import annotations

import pytest

from bug_bonsai.algorithms.hdd_html import hdd_html
from bug_bonsai.models import Outcome


def test_hdd_html_removes_unrelated_subtrees_and_hoists_wrappers() -> None:
    source = """\
<html>
  <head>
    <title>App</title>
    <meta charset="utf-8" />
  </head>
  <body>
    <header><h1>Title</h1></header>
    <nav><a href="/home">Home</a><a href="/about">About</a></nav>
    <main>
      <section class="card"><p>Stats</p></section>
      <script>boom()</script>
    </main>
    <footer><p>Footer</p></footer>
  </body>
</html>
"""

    def test(doc: str) -> Outcome:
        lines = [line.strip() for line in doc.splitlines() if line.strip()]
        if not lines or lines[0] != "<html>" or lines[-1] != "</html>":
            return Outcome.UNRESOLVED
        return Outcome.FAIL if "boom()" in doc else Outcome.PASS

    minimized = hdd_html(source, test)

    assert "head" not in minimized
    assert "nav" not in minimized
    assert "body" not in minimized
    assert "main" not in minimized
    assert "footer" not in minimized
    assert "section" not in minimized
    assert "<script>boom()</script>" in minimized
    assert minimized.strip().startswith("<html>")
    assert minimized.strip().endswith("</html>")


def test_hdd_html_prunes_unused_attributes() -> None:
    source = '<div id="main" class="box large" data-track="123" role="crash">hi</div>'

    def test(doc: str) -> Outcome:
        return Outcome.FAIL if 'role="crash"' in doc else Outcome.PASS

    minimized = hdd_html(source, test)

    assert 'role="crash"' in minimized
    assert 'id="main"' not in minimized
    assert 'class="box large"' not in minimized
    assert 'data-track="123"' not in minimized


def test_hdd_html_preserves_interacting_elements() -> None:
    source = """\
<html>
  <div><p>noise 1</p></div>
  <span id="a">alpha</span>
  <div><p>noise 2</p></div>
  <span id="b">beta</span>
  <div><p>noise 3</p></div>
</html>
"""

    def test(doc: str) -> Outcome:
        return Outcome.FAIL if ('id="a"' in doc and 'id="b"' in doc) else Outcome.PASS

    minimized = hdd_html(source, test)

    assert "noise 1" not in minimized
    assert "noise 2" not in minimized
    assert "noise 3" not in minimized
    assert 'id="a"' in minimized
    assert 'id="b"' in minimized


@pytest.mark.parametrize("outcome", [Outcome.PASS, Outcome.UNRESOLVED])
def test_hdd_html_raises_when_initial_input_does_not_fail(outcome: Outcome) -> None:
    with pytest.raises(ValueError, match="does not reproduce"):
        hdd_html("<html></html>", lambda _: outcome)
