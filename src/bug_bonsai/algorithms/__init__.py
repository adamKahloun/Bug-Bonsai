"""Delta-debugging shrinking algorithms and extension-based strategy selection."""

from __future__ import annotations

from pathlib import Path

from bug_bonsai.algorithms.tree_sitter_ast import TS_EXTENSION_LANGUAGES

__all__ = [
    "ddmin",
    "formats",
    "hdd_html",
    "hdd_json",
    "probdd",
    "python_ast",
    "tree_sitter_ast",
    "EXTENSION_STRATEGIES",
    "detect_strategy",
]

# Maps lowercase file extensions to default (strategy, mode) pairs.
EXTENSION_STRATEGIES: dict[str, tuple[str, str]] = {
    ".json": ("hdd_json", "json"),
    ".ipynb": ("hdd_json", "json"),
    ".har": ("hdd_json", "json"),
    ".yaml": ("hdd_yaml", "yaml"),
    ".yml": ("hdd_yaml", "yaml"),
    ".toml": ("hdd_toml", "toml"),
    ".csv": ("hdd_csv", "csv"),
    ".tsv": ("hdd_csv", "tsv"),
    ".html": ("hdd_html", "html"),
    ".htm": ("hdd_html", "html"),
    ".xml": ("hdd_xml", "xml"),
    ".svg": ("hdd_xml", "xml"),
    ".py": ("python_ast", "ast"),
    ".pyi": ("python_ast", "ast"),
    **{ext: ("tree_sitter", lang) for ext, lang in TS_EXTENSION_LANGUAGES.items()},
}

DEFAULT_STRATEGY: tuple[str, str] = ("ddmin", "lines")


def detect_strategy(path: str | Path) -> tuple[str, str]:
    """Select the default ``(strategy, mode)`` pair from a file extension."""
    suffix = Path(path).suffix.lower()
    return EXTENSION_STRATEGIES.get(suffix, DEFAULT_STRATEGY)
