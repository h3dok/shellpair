"""Exact find-and-replace edits on a text, shared by `patch_file` (hosts) and `memory_patch`."""

import itertools


class EditError(Exception):
    """The edits cannot be applied; the message is for the model, nothing was changed."""


def _squash(value: str) -> str:
    return " ".join(value.split())


def _hint(text: str, old: str) -> str:
    """Why an exact match failed, when it is a whitespace or line-ending slip."""
    if "\r\n" in text and "\r\n" not in old and "\n" in old:
        return "The file uses CRLF line endings; put \\r\\n between the lines of 'old'. Nothing was changed."
    if _squash(old) in _squash(text):
        return (
            "The words are there but whitespace differs (indentation, tabs, trailing spaces). "
            "Read the file again and copy the lines exactly. Nothing was changed."
        )
    first = next((line.strip() for line in old.splitlines() if line.strip()), "")
    if first and first in text:
        return (
            f"Its first line ({first[:60]!r}) exists, but the following lines differ: the file "
            "may have changed. Read it again. Nothing was changed."
        )
    return "Read the file again and copy the text exactly. Nothing was changed."


def apply_edits(text: str, edits: list[dict]) -> str:
    """Apply exact-match replacements to the ORIGINAL text; all of them or none."""
    if not isinstance(edits, list) or not edits:
        raise EditError("edits must be a non-empty list of {old, new}.")
    spans: list[tuple[int, int, str]] = []
    for i, edit in enumerate(edits, 1):
        if not isinstance(edit, dict) or not isinstance(edit.get("old"), str) or not isinstance(
            edit.get("new"), str
        ):
            raise EditError(f"Edit {i} must be an object with text fields 'old' and 'new'.")
        old = edit["old"]
        if not old:
            raise EditError(f"Edit {i}: 'old' is empty; to create or replace a whole file write it whole.")
        count = text.count(old)
        if count == 0:
            raise EditError(f"Edit {i}: 'old' was not found in the file. {_hint(text, old)}")
        if count > 1:
            raise EditError(
                f"Edit {i}: 'old' matches {count} places. Include more surrounding lines so it "
                "matches exactly one. Nothing was changed."
            )
        start = text.index(old)
        spans.append((start, start + len(old), edit["new"]))
    spans.sort()
    for (_, end, _), (start, _, _) in itertools.pairwise(spans):
        if start < end:
            raise EditError("The edits overlap. Merge them into one. Nothing was changed.")
    out, pos = [], 0
    for start, end, new in spans:
        out += [text[pos:start], new]
        pos = end
    out.append(text[pos:])
    return "".join(out)
