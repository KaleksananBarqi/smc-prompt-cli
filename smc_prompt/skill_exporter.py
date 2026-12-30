"""Render dan ekspor template ``SKILL.md`` kanonis untuk ``smc-prompt-cli``.

Satu sumber kebenaran (*single source of truth*) disimpan di
``smc_prompt/templates/analyst_skill_template.md.j2`` dan dipakai bersama oleh
flag CLI ``--export-skill`` serta salinan siap pakai di
``integrations/skill/smc-analyst/SKILL.md``.
"""

from __future__ import annotations

from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Literal

from jinja2 import Environment, StrictUndefined, TemplateError

from . import config as cfg
from .errors import SmcPromptError

TEMPLATE_PACKAGE = "smc_prompt"
TEMPLATE_DIR = "templates"
SKILL_TEMPLATE_NAME = "analyst_skill_template.md.j2"
OUTLOOK_SKILL_TEMPLATE_NAME = "outlook_skill_template.md.j2"


@lru_cache(maxsize=1)
def load_skill_template_text() -> str:
    """Baca template kanonis ``analyst_skill_template.md.j2`` sekali per proses."""

    try:
        asset = resources.files(TEMPLATE_PACKAGE).joinpath(
            TEMPLATE_DIR, SKILL_TEMPLATE_NAME
        )
        return asset.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError) as exc:  # pragma: no cover
        raise SmcPromptError(f"Analyst skill template asset not found ({exc}).")


@lru_cache(maxsize=1)
def load_outlook_skill_template_text() -> str:
    """Baca template kanonis ``outlook_skill_template.md.j2`` sekali per proses."""

    try:
        asset = resources.files(TEMPLATE_PACKAGE).joinpath(
            TEMPLATE_DIR, OUTLOOK_SKILL_TEMPLATE_NAME
        )
        return asset.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError) as exc:  # pragma: no cover
        raise SmcPromptError(f"Outlook skill template asset not found ({exc}).")


def _tidy_markdown(text: str) -> str:
    """Normalkan ke LF tanpa trailing whitespace dengan tepat satu newline akhir."""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + "\n"


def _skill_env() -> Environment:
    """Buat environment Jinja ketat untuk rendering template skill."""

    return Environment(
        undefined=StrictUndefined,
        keep_trailing_newline=False,
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=False,
        newline_sequence="\n",
    )


def render_analyst_skill(*, include_frontmatter: bool = True) -> str:
    """Render isi ``SKILL.md`` analis setup lengkap atau tanpa YAML frontmatter."""

    try:
        template = _skill_env().from_string(load_skill_template_text())
        rendered = template.render(
            INCLUDE_FRONTMATTER=include_frontmatter,
            SKILL_PROTOCOL_VERSION=cfg.SKILL_PROTOCOL_VERSION,
        )
    except TemplateError as exc:
        raise SmcPromptError(f"Analyst skill template rendering failed: {exc}.")

    return _tidy_markdown(rendered)


def render_outlook_skill(*, include_frontmatter: bool = True) -> str:
    """Render isi ``SKILL.md`` Market Outlook lengkap atau tanpa YAML frontmatter."""

    try:
        template = _skill_env().from_string(load_outlook_skill_template_text())
        rendered = template.render(
            INCLUDE_FRONTMATTER=include_frontmatter,
            OUTLOOK_PROTOCOL_VERSION=cfg.OUTLOOK_PROTOCOL_VERSION,
        )
    except TemplateError as exc:
        raise SmcPromptError(f"Outlook skill template rendering failed: {exc}.")

    return _tidy_markdown(rendered)


def export_skill_file(
    target_path: str | Path,
    *,
    include_frontmatter: bool = True,
    skill_kind: Literal["analyst", "outlook"] = "analyst",
) -> Path:
    """Tulis hasil render ``SKILL.md`` ke ``target_path`` (UTF-8, LF)."""

    raw = str(target_path)
    dest = Path(raw).expanduser()
    # Bila path berupa direktori atau diakhiri separator, simpan sebagai SKILL.md di dalamnya.
    if raw.endswith(("/", "\\")) or (dest.exists() and dest.is_dir()):
        dest = dest / "SKILL.md"

    if skill_kind == "outlook":
        content = render_outlook_skill(include_frontmatter=include_frontmatter)
    else:
        content = render_analyst_skill(include_frontmatter=include_frontmatter)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8", newline="\n")
    return dest
