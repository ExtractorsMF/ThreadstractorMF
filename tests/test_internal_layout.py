"""Internal features must not depend on public CLI or scraper facades."""

from __future__ import annotations

import ast
from pathlib import Path

import threadstractormf.api as api
import threadstractormf.cli as cli
from threadstractormf._discovery import RequestTemplate
from threadstractormf.downloader import is_valid_media_url


def test_facade_exports_remain_available_after_grouping():
    assert api.ThreadsAPI
    assert api._parse_post_node
    assert api._guess_ext
    assert api._StaleTemplate
    assert cli.app
    assert cli._execute_scrape
    assert RequestTemplate
    assert is_valid_media_url


def test_internal_features_do_not_import_public_facades():
    root = Path(__file__).resolve().parents[1] / "threadstractormf" / "_internal"
    forbidden = {"threadstractormf.api", "threadstractormf.cli"}
    for folder in ("scrape", "discovery", "download"):
        for path in (root / folder).glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            imports = {
                node.module for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
            } | {
                alias.name for node in ast.walk(tree)
                if isinstance(node, ast.Import)
                for alias in node.names
            }
            assert not imports & forbidden, path
