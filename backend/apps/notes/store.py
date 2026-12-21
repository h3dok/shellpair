"""
The operator's notes: a plain directory of files and folders (`SHELLPAIR_NOTES_DIR`) shown as
the file tree of the sidebar. Notes, scripts, anything; text up to `MAX_TEXT_BYTES` is edited in
the app, the rest is kept, shown (images, PDF) or downloaded.

Every path is relative to that root and goes through `Store.resolve`, which refuses
absolute paths, `..` and anything that ends up outside the root once symlinks are followed.

`hidden(path)` is the one rule for what the agent and its search never see: a path with a
component that starts with a dot (`.private/x.md`, `.env`). The operator sees everything.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

from django.conf import settings

# Bigger files, and files that are not UTF-8, are stored but not opened in the editor.
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_TREE_ENTRIES = 5000
_TMP_PREFIX = ".write-"
# Partial downloads of the agent (`apps/agent/sandbox.py`) and our own temp files: never listed.
_TMP_PREFIXES = (_TMP_PREFIX, ".part-")
# Made with the root, empty, so the operator sees in the tree what goes where: where the agent
# keeps its own files (the rules in `backend/memory` send it there), and the operator's snippets
# (`SNIPPETS_DIR`: the buttons of the Snippets pane, typed into a terminal).
SNIPPETS_DIR = "snippets"
FOLDERS = (
    "agent/plan", "agent/runbooks", "agent/mcp", "agent/skills", "agent/groups", SNIPPETS_DIR
)
# What the folders are for, told to the operator: (file in the notes, its text in `readme/`).
# The last one is the marker: while it is there nothing is written, so a deleted root README
# stays deleted.
READMES = (("README.md", "notes.md"), ("agent/README.md", "agent.md"))
README_DIR = Path(__file__).parent / "readme"
# A README written into a folder of `FOLDERS` when the folder is made (also when a deleted one
# comes back), never replacing a file: its text in `readme/`.
FOLDER_READMES = {SNIPPETS_DIR: "snippets.md"}
# A ready set of snippets (`seed/snippets/`, the same tree), copied into `snippets/` while it has no
# snippet in it (a new install, or an update of one that never had any), never replacing a file.
SEED_DIR = Path(__file__).parent / "seed"
MAX_SEARCH_HITS = 100
MAX_HITS_PER_FILE = 5
# Shown in the browser as they are. No SVG or HTML: they would run scripts on our origin.
INLINE_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".pdf": "application/pdf",
}


class NotesError(Exception):
    """The request cannot be done; the message is for the operator or the model."""


class NotesMissing(NotesError):
    """The file or folder does not exist."""


class NotesConflict(NotesError):
    """The file was changed by someone else after it was read."""


class NotesExists(NotesError):
    """Something with that name is already there."""


def hidden(rel: str) -> bool:
    """True for what the agent and its search must not see: any name starting with a dot."""
    return any(part.startswith(".") for part in PurePosixPath(rel).parts if part != ".")


def inline_type(name: str) -> str | None:
    return INLINE_TYPES.get(PurePosixPath(name).suffix.lower())


def _checked(rel: str) -> PurePosixPath:
    rel = (rel or "").strip().replace("\\", "/")
    if "\0" in rel:
        raise NotesError("Invalid path.")
    posix = PurePosixPath(rel or ".")
    if posix.is_absolute() or ".." in posix.parts:
        raise NotesError("Paths are relative to the notes root (no leading '/', no '..').")
    if any(part.startswith(_TMP_PREFIX) for part in posix.parts):
        raise NotesError("That name is reserved.")
    return posix


def revision(path: Path) -> str:
    """Changes whenever the file does ("" when it does not exist); guards concurrent edits."""
    try:
        return str(path.stat().st_mtime_ns)
    except FileNotFoundError:
        return ""


class Store:
    """The notes folder of the installation."""

    def __init__(self) -> None:
        self.root = Path(settings.SHELLPAIR_NOTES_DIR).resolve()

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.root.chmod(0o700)
        for folder in FOLDERS:
            path = self.root / folder
            if path.is_dir():
                continue
            path.mkdir(parents=True, exist_ok=True)
            if folder in FOLDER_READMES:
                self._write_new(f"{folder}/README.md", FOLDER_READMES[folder])
        if SNIPPETS_DIR in FOLDERS:
            self._seed_snippets()
        if READMES and not (self.root / READMES[-1][0]).exists():
            self._add_readmes()

    def _seed_snippets(self) -> None:
        """The ready snippets, only into a `snippets/` that holds nothing but its README."""
        folder = self.root / SNIPPETS_DIR
        readme = folder / "README.md"
        if any(p.is_file() and p != readme for p in folder.rglob("*")):
            return
        for source in sorted((SEED_DIR / SNIPPETS_DIR).rglob("*")):
            if source.is_file():
                self._write_new(
                    f"{SNIPPETS_DIR}/{source.relative_to(SEED_DIR / SNIPPETS_DIR).as_posix()}",
                    source,
                )

    def _add_readmes(self) -> None:
        for path, source in READMES:
            self._write_new(path, source)

    def _write_new(self, path: str, source: str | Path) -> None:
        """Our text (`readme/<source>`, or a file of ours) as the note `path`, unless there is one."""
        text = (source if isinstance(source, Path) else README_DIR / source).read_text(
            encoding="utf-8"
        )
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(target, "x", encoding="utf-8") as file:  # never replaces
                file.write(text)
        except FileExistsError:
            pass

    def resolve(self, rel: str) -> Path:
        posix = _checked(rel)
        target = (self.root / posix).resolve()  # a link out of the root lands outside
        if target != self.root and not target.is_relative_to(self.root):
            raise NotesError("That path is outside the notes.")
        return target

    def _entry(self, rel: str) -> Path:
        """`rel` with its parent checked and the leaf not followed (a link is the link itself)."""
        posix = _checked(rel)
        if posix == PurePosixPath("."):
            raise NotesError("That is the notes root.")
        return self.resolve(posix.parent.as_posix()) / posix.name

    def display(self, path: Path) -> str:
        rel = path.relative_to(self.root).as_posix()
        return "" if rel == "." else rel

    def tree(self) -> list[dict]:
        """Nested folders (`children`) and files (`size`), folders first; no symbolic links."""
        budget = [MAX_TREE_ENTRIES]

        def walk(folder: Path) -> list[dict]:
            nodes = []
            for e in sorted(os.scandir(folder), key=lambda e: (not e.is_dir(), e.name.lower())):
                if budget[0] <= 0:
                    break
                if e.is_symlink() or e.name.startswith(_TMP_PREFIXES):
                    continue
                budget[0] -= 1
                node = {"name": e.name, "path": Path(e.path).relative_to(self.root).as_posix()}
                if e.is_dir():
                    nodes.append({**node, "type": "dir", "children": walk(Path(e.path))})
                else:
                    nodes.append({**node, "type": "file", "size": e.stat().st_size})
            return nodes

        return walk(self.root) if self.root.is_dir() else []

    def search(self, query: str, *, include_hidden: bool = True, under: str = "") -> dict:
        """
        Notes whose name contains `query` (`files`), folders whose name does (`folders`) and
        lines that contain it (`matches`), case ignored. Only text up to `MAX_TEXT_BYTES` is looked into. The lines are found by ripgrep
        (in the image), or by a plain read of every file where it is not installed; an index
        would go behind this one function. `under`: only in that folder (the snippets pane).
        """
        needle = query.strip().lower()
        out: dict = {"files": [], "folders": [], "matches": [], "truncated": False}
        folder = self.display(self.resolve(under)) if under else ""
        if not needle or not self.root.is_dir() or not (self.root / folder).is_dir():
            return out

        def inside(rel: str) -> bool:
            return not folder or rel.startswith(f"{folder}/")

        files = [
            rel for rel, _ in self._files(include_hidden)
            if inside(rel) and needle in rel.rsplit("/", 1)[-1].lower()
        ]
        folders = [
            rel for rel in self._folders(include_hidden)
            if inside(rel) and needle in rel.rsplit("/", 1)[-1].lower()
        ]
        matches = self._grep_rg(needle, include_hidden, folder)
        if matches is None:
            matches = self._grep_python(needle, include_hidden, inside)
        out["truncated"] = any(len(hits) > MAX_SEARCH_HITS for hits in (files, folders, matches))
        out["files"] = files[:MAX_SEARCH_HITS]
        out["folders"] = folders[:MAX_SEARCH_HITS]
        out["matches"] = matches[:MAX_SEARCH_HITS]
        return out

    def _folders(self, include_hidden: bool):
        """Every folder as a relative path, sorted; no temp folders, no symlinks."""
        for folder, dirs, _ in os.walk(self.root):
            dirs[:] = sorted(
                d for d in dirs
                if not d.startswith(_TMP_PREFIXES)
                and (include_hidden or not d.startswith("."))
                and not (Path(folder) / d).is_symlink()
            )
            for d in dirs:
                yield (Path(folder) / d).relative_to(self.root).as_posix()

    def _files(self, include_hidden: bool):
        """Every file as (relative path, path), sorted; no temp files, no symlinks."""
        for folder, dirs, names in os.walk(self.root):
            dirs[:] = sorted(
                d for d in dirs
                if not d.startswith(_TMP_PREFIXES)
                and (include_hidden or not d.startswith("."))
            )
            for name in sorted(names):
                path = Path(folder) / name
                if name.startswith(_TMP_PREFIXES) or path.is_symlink():
                    continue
                if include_hidden or not name.startswith("."):
                    yield path.relative_to(self.root).as_posix(), path

    def _grep_rg(self, needle: str, include_hidden: bool, folder: str = "") -> list[dict] | None:
        """Lines with `needle` by ripgrep; None when it cannot be asked (not installed, failed)."""
        rg = shutil.which("rg")
        if rg is None or "\n" in needle:
            return None
        cmd = [
            rg, "--fixed-strings", "--ignore-case", "--line-number", "--no-heading", "--null",
            "--color", "never", "--no-messages", "--no-ignore", "--sort", "path",
            "--max-count", str(MAX_HITS_PER_FILE), "--max-filesize", str(MAX_TEXT_BYTES),
            *(f"--glob=!{prefix}*" for prefix in _TMP_PREFIXES),
        ]
        if include_hidden:  # without it ripgrep skips dot names, which is the agent's rule
            cmd.append("--hidden")
        try:
            done = subprocess.run(
                [*cmd, "-e", needle, "--", f"./{folder}" if folder else "."], cwd=self.root, capture_output=True, timeout=20,
                stdin=subprocess.DEVNULL, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode not in (0, 1):  # 1 = nothing found
            return None
        matches = []
        for row in done.stdout.split(b"\n"):
            path, _, rest = row.partition(b"\0")
            number, _, text = rest.partition(b":")
            if not number.isdigit():
                continue
            matches.append({
                "path": path.decode("utf-8", errors="replace").removeprefix("./"),
                "line": int(number),
                "text": text.decode("utf-8", errors="ignore").strip()[:200],
            })
        return matches

    def _grep_python(
        self, needle: str, include_hidden: bool, inside=lambda rel: True
    ) -> list[dict]:
        matches: list[dict] = []
        for rel, path in self._files(include_hidden):
            if not inside(rel):
                continue
            try:
                if path.stat().st_size > MAX_TEXT_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            if b"\0" in data[:8192]:
                continue
            found = 0
            for number, line in enumerate(data.decode("utf-8", errors="ignore").splitlines(), 1):
                if needle in line.lower():
                    matches.append({"path": rel, "line": number, "text": line.strip()[:200]})
                    found += 1
                    if found >= MAX_HITS_PER_FILE:
                        break
            if len(matches) > MAX_SEARCH_HITS:
                break
        return matches

    def file(self, rel: str) -> Path:
        path = self.resolve(rel)
        if not path.exists():
            raise NotesMissing(f"{rel!r} does not exist.")
        if not path.is_file():
            raise NotesError(f"{rel!r} is a folder, not a file.")
        return path

    def read(self, rel: str) -> dict:
        """The file's state; `content` is None when it is not text the editor can take."""
        path = self.file(rel)
        size = path.stat().st_size
        content = None
        if size <= MAX_TEXT_BYTES:
            data = path.read_bytes()
            if b"\0" not in data:
                try:
                    content = data.decode("utf-8")
                except UnicodeDecodeError:
                    pass
        return {
            "path": self.display(path),
            "content": content,
            "size": size,
            "revision": revision(path),
            "inline": inline_type(path.name) is not None,
            "limit": MAX_TEXT_BYTES,
        }

    def write_text(self, rel: str, content: str, *, expected_revision: str | None = None) -> Path:
        """
        Create or replace a text file (missing folders are made). With `expected_revision` the
        write is refused when the file changed since ("" = it must not exist yet).
        """
        path = self.resolve(rel)
        if path == self.root or path.is_dir():
            raise NotesError(f"{rel or '.'!r} is a folder.")
        data = content.encode("utf-8")
        if len(data) > MAX_TEXT_BYTES:
            raise NotesError(f"The file would exceed {MAX_TEXT_BYTES} bytes.")
        if expected_revision is not None and revision(path) != expected_revision:
            if expected_revision == "":
                raise NotesExists(f"{self.display(path)} already exists.")
            raise NotesConflict(f"{self.display(path)} changed since it was opened.")
        self._replace(path, [data])
        return path

    def write_chunks(self, rel: str, chunks, *, overwrite: bool = False) -> Path:
        """Store an upload of any kind and size."""
        path = self.resolve(rel)
        if path == self.root or path.is_dir():
            raise NotesError(f"{rel or '.'!r} is a folder.")
        if path.exists() and not overwrite:
            raise NotesExists(f"{self.display(path)} already exists.")
        self._replace(path, chunks)
        return path

    def _replace(self, path: Path, chunks) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=_TMP_PREFIX)
        try:
            with os.fdopen(fd, "wb") as f:
                for chunk in chunks:
                    f.write(chunk)
            os.chmod(tmp, mode)
            os.replace(tmp, path)  # atomic: a reader never sees half a file
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def make_dir(self, rel: str) -> Path:
        path = self._entry(rel)
        if path.exists() or path.is_symlink():
            raise NotesExists(f"{self.display(path)} already exists.")
        path.mkdir(parents=True)
        return path

    def delete(self, rel: str) -> None:
        """Remove a file, a link (itself, not its target) or a folder with everything in it."""
        entry = self._entry(rel)
        if entry.is_symlink() or entry.is_file():
            entry.unlink()
        elif entry.is_dir():
            shutil.rmtree(entry)
        else:
            raise NotesMissing(f"{rel!r} does not exist.")

    def move(self, src: str, dst: str) -> Path:
        """Rename or move; nothing is replaced and a folder cannot go into itself."""
        source, target = self._entry(src), self._entry(dst)
        if not (source.is_symlink() or source.exists()):
            raise NotesMissing(f"{src!r} does not exist.")
        if target.exists() or target.is_symlink():
            raise NotesExists(f"{self.display(target)} already exists.")
        if source.is_dir() and not source.is_symlink() and target.is_relative_to(source):
            raise NotesError("A folder cannot be moved into itself.")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        return target
