"""The docs for AI agents: llms.txt, llms-full.txt and the jobgate skill."""

from __future__ import annotations

import re
from pathlib import Path

import msgspec
import pytest

from jobgate.app import openapi_document
from jobgate.init import DOCS
from jobgate.llmsdoc import (
    FULL_PAGES,
    SKILL_URL,
    absolute_links,
    job_request_table,
    llms_full,
    llms_index,
    main,
    page_url,
)
from jobgate.models import JobRequest

ROOT = Path(__file__).parent.parent
DOCS_DIR = ROOT / "docs"
SKILL = ROOT / "skills" / "jobgate" / "SKILL.md"


def test_files_are_current() -> None:
    """docs/llms.txt and llms-full.txt match the code: `just docs` rewrites them."""
    stale = "is stale: run `just docs` (python -m jobgate.llmsdoc docs)"
    assert (DOCS_DIR / "llms.txt").read_text(encoding="utf-8") == llms_index(), stale
    assert (DOCS_DIR / "llms-full.txt").read_text(encoding="utf-8") == llms_full(
        DOCS_DIR
    ), stale


def test_main_writes_both(tmp_path: Path) -> None:
    for page in FULL_PAGES:
        target = tmp_path / page
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((DOCS_DIR / page).read_text())
    assert main([str(tmp_path)]) == 0
    assert (tmp_path / "llms.txt").read_text() == llms_index()
    assert (tmp_path / "llms-full.txt").read_text() == llms_full(tmp_path)


@pytest.mark.parametrize(
    ("page", "url"),
    [
        ("index.md", DOCS),
        ("http-api.md", f"{DOCS}http-api/"),
        ("admin/settings.md", f"{DOCS}admin/settings/"),
        ("reference/openapi.json", f"{DOCS}reference/openapi.json"),
    ],
)
def test_page_url(page: str, url: str) -> None:
    assert page_url(page) == url


def test_absolute_links() -> None:
    text = (
        "[a](configuration.md#secrets) [b](../http-api.md) [c](https://x.org) "
        "[d](#here) [e](../reference/index.html) [f](./schedulers.md)"
    )
    assert absolute_links(text, "admin/operations.md") == (
        f"[a]({DOCS}admin/configuration/#secrets) [b]({DOCS}http-api/) "
        f"[c](https://x.org) [d](#here) [e]({DOCS}reference/index.html) "
        f"[f]({DOCS}admin/schedulers/)"
    )


def _doc_of(url: str) -> Path | None:
    """The docs file a docs-site URL is built from, or None if it isn't one."""
    if not url.startswith(DOCS):
        return None
    path = url.removeprefix(DOCS).split("#")[0]
    if not path:
        return DOCS_DIR / "index.md"
    if path.endswith("/"):
        return DOCS_DIR / f"{path.rstrip('/')}.md"
    return DOCS_DIR / path


def test_every_link_to_the_docs_leads_to_a_page() -> None:
    urls = re.findall(r"\]\((https?://[^)\s]+)\)", llms_index() + llms_full(DOCS_DIR))
    checked = 0
    for url in set(urls):
        if url == SKILL_URL:
            continue  # published by `just docs` from skills/
        doc = _doc_of(url)
        if doc is not None:
            assert doc.exists(), url
            checked += 1
    assert checked >= 10


def test_full_guide_has_every_request_field() -> None:
    table = job_request_table(openapi_document())
    for field in msgspec.structs.fields(JobRequest):
        assert f"| `{field.name}` |" in table
    assert "| `program` | string | required |" in table
    assert "| `args` | list of string | `[]` |" in table
    assert "| `queue` | string or null | unset |" in table


def test_index_follows_llms_txt() -> None:
    index = llms_index()
    lines = index.splitlines()
    assert lines[0] == "# jobgate"
    assert lines[2].startswith("> ")
    assert f"]({DOCS}llms-full.txt)" in index and f"]({SKILL_URL})" in index
    assert "## Optional" in index


# --- the skill ---------------------------------------------------------------------


def frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "SKILL.md starts with YAML frontmatter"
    return dict(
        line.split(": ", 1) for line in match.group(1).splitlines() if ": " in line
    )


def test_skill_frontmatter() -> None:
    meta = frontmatter(SKILL.read_text(encoding="utf-8"))
    assert meta["name"] == SKILL.parent.name == "jobgate"
    assert re.fullmatch(r"[a-z0-9-]{1,64}", meta["name"])
    assert 0 < len(meta["description"]) <= 1024
    assert "<" not in meta["description"] and ">" not in meta["description"]


def test_skill_speaks_the_current_api() -> None:
    text = SKILL.read_text(encoding="utf-8")
    for word in (
        '"program"',
        '"args"',
        '"environment"',
        "Jobgate-Caller-Token",
        '"final": true',
        "/api/v1/tokens",
        "/.well-known/jobgate",
        f"{DOCS}llms-full.txt",
    ):
        assert word in text, word
    assert '"command"' not in text


def test_skill_is_published_and_linked() -> None:
    recipe = (ROOT / "dev-env" / "container.just").read_text(encoding="utf-8")
    assert "skills/jobgate/SKILL.md site/skills/jobgate/SKILL.md" in recipe
    assert SKILL_URL in (DOCS_DIR / "index.md").read_text(encoding="utf-8")
    assert f"{DOCS}skills/jobgate/SKILL.md" == SKILL_URL
