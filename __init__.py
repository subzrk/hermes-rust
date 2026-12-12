"""Hermes plugin ``rust``: Rust skills plus the ``rust_check`` tool.

Skills load as ``rust:best-practices``, ``rust:review`` and ``rust:port``; their reference
files load on demand through ``skill_view(name, file_path=...)``.
"""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_SKILLS_DIR = Path(__file__).resolve().parent / "skills"

# Listing descriptions: Hermes shows these in every session, so they stay under 60 characters.
SKILLS = (
    ("best-practices", "Use when writing or changing Rust. Idioms, errors, APIs."),
    ("review", "Use when reviewing Rust code. Ranked findings with fixes."),
    ("port", "Use when porting code or a system to Rust. Keep behavior."),
)

TOOLSET = "rust"


def register(ctx) -> None:
    for name, description in SKILLS:
        try:
            ctx.register_skill(name=name, path=_SKILLS_DIR / name / "SKILL.md", description=description)
        except Exception as exc:  # one bad skill must not take the rest of the plugin down
            logger.warning("rust plugin: could not register skill %s (%s)", name, exc)

    try:
        from . import rust_check
    except ImportError:  # loaded outside a package (tests, validators)
        import rust_check  # type: ignore[no-redef]

    ctx.register_tool(
        name="rust_check",
        toolset=TOOLSET,
        schema=rust_check.SCHEMA,
        handler=rust_check.handler,
        check_fn=rust_check.cargo_available,
        description=rust_check.SCHEMA["description"],
        emoji="🦀",
    )
