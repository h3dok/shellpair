"""
Skills: what we know about working on one kind of equipment (`backend/memory/skills/<name>.md`).

Too long for every prompt, so each file is a deferred capability: the prompt carries its
`description` line, and the text reaches the model when it calls `load_capability`
(`skill_<name>`). The files are ours, like the rules: part of the code, changed by a deploy.
What the agent learns on top goes into its own note (`memory/skills.md`).
"""

from pydantic_ai.capabilities import Capability

from . import memory

SKILLS_DIR = memory.RULES_DIR / "skills"


def _parse(text: str) -> tuple[str, str]:
    """`(description, body)` of a skill file: `---`, `description: …`, `---`, then the text."""
    _, head, body = text.split("---\n", 2)
    return head.strip().removeprefix("description:").strip(), body.strip()


def capabilities() -> list[Capability]:
    """Every skill file as a deferred capability. Read on every run: an edit needs no restart."""
    found = []
    for path in sorted(SKILLS_DIR.glob("*.md")):
        description, body = _parse(path.read_text(encoding="utf-8"))
        note = memory.rule("skills").format(name=path.stem)
        found.append(
            Capability(
                id=f"skill_{path.stem}",
                description=description,
                instructions=f"{body}\n\n{note}",
                defer_loading=True,
            )
        )
    return found
