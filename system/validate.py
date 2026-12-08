"""Read-only structural checks for the design-history dual-schema configuration.

This is not a COPYS audit. It does not verify historical claims, individual
cards, source independence, source contents, illustration placement, or rights.
"""

from __future__ import annotations

import argparse
from pathlib import Path, PurePosixPath, PureWindowsPath
import sys

import yaml


CORE = frozenset("person institution place work publication term procedure event".split())
EXTENSIONS = frozenset("family political_entity civilization culture building archive concept".split())
PROFILES = {"copys_core": CORE, "handbook_extension": EXTENSIONS}
CHAPTERS = frozenset(range(1, 38))
PDF_PAGES = 1573


class UniqueKeyLoader(yaml.SafeLoader):
    """Reject repeated YAML keys rather than silently accepting the last one."""


def _unique_mapping(loader: UniqueKeyLoader, node: yaml.nodes.MappingNode) -> dict:
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        if not isinstance(key, str):
            raise yaml.constructor.ConstructorError(
                None, None, "mapping keys must be strings", key_node.start_mark
            )
        if key in result:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate mapping key {key!r}", key_node.start_mark
            )
        result[key] = loader.construct_object(value_node)
    return result


UniqueKeyLoader.add_constructor("tag:yaml.org,2002:map", _unique_mapping)


def _load(path: Path, errors: list[str]) -> dict | None:
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueKeyLoader)
    except (OSError, UnicodeError, yaml.YAMLError, RecursionError) as exc:
        errors.append(f"{path.name}: cannot read YAML: {exc}")
        return None
    if not isinstance(data, dict):
        errors.append(f"{path.name}: expected a top-level mapping")
        return None
    return data


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value == value.strip()


def _whole(value: object) -> bool:
    return type(value) is int


def _objects(data: dict, key: str, where: str, errors: list[str]) -> list:
    value = data.get(key)
    if isinstance(value, list):
        return value
    errors.append(f"{where}.{key}: expected a list")
    return []


def _taxonomy(data: dict, errors: list[str]) -> None:
    root = "taxonomy.yml"
    version = data.get("taxonomy_version")
    if not (_text(version) or (_whole(version) and version > 0)):
        errors.append(f"{root}.taxonomy_version: expected a nonempty string or positive integer")

    seen: set[str] = set()
    by_profile: dict[str, set[str]] = {profile: set() for profile in PROFILES}
    classes = _objects(data, "classes", root, errors)
    if len(classes) != len(CORE | EXTENSIONS):
        errors.append(f"{root}.classes: expected 15 rows, got {len(classes)}")
    for position, entry in enumerate(classes, 1):
        prefix = f"{root}.classes[{position}]"
        if not isinstance(entry, dict):
            errors.append(f"{prefix}: expected a mapping")
            continue
        class_id, profile = entry.get("id"), entry.get("profile")
        if not _text(class_id):
            errors.append(f"{prefix}.id: expected a nonempty string")
        elif class_id in seen:
            errors.append(f"{prefix}.id: duplicate class {class_id!r}")
        else:
            seen.add(class_id)
        if not _text(entry.get("label_zh")):
            errors.append(f"{prefix}.label_zh: expected a nonempty label")
        if not isinstance(profile, str) or profile not in PROFILES:
            errors.append(f"{prefix}.profile: expected copys_core or handbook_extension")
        elif _text(class_id):
            by_profile[profile].add(class_id)
    for profile, expected in PROFILES.items():
        missing, extra = expected - by_profile[profile], by_profile[profile] - expected
        if missing:
            errors.append(f"{root}.{profile}: missing class IDs: {', '.join(sorted(missing))}")
        if extra:
            errors.append(f"{root}.{profile}: unexpected class IDs: {', '.join(sorted(extra))}")


def _local_reading(root: Path, value: object, prefix: str, required: bool, errors: list[str]) -> None:
    if value in (None, "") and not required:
        return
    if not _text(value):
        errors.append(f"{prefix}: expected a repository-relative file path")
        return
    posix = PurePosixPath(value)
    if (
        "\\" in value
        or ":" in value
        or any(ord(char) < 32 for char in value)
        or PureWindowsPath(value).drive
        or posix.is_absolute()
        or any(piece in ("", ".", "..") for piece in value.split("/"))
    ):
        errors.append(f"{prefix}: unsafe repository-relative path {value!r}")
        return
    try:
        resolved = (root / posix).resolve(strict=False)
        if not resolved.is_relative_to(root):
            errors.append(f"{prefix}: path escapes repository via symlink: {value!r}")
        elif required and not resolved.is_file():
            errors.append(f"{prefix}: local reading file missing: {value!r}")
    except (OSError, RuntimeError, ValueError) as exc:
        errors.append(f"{prefix}: cannot inspect path {value!r}: {exc}")


def _sources(data: dict, repo: Path, require_paths: bool, errors: list[str]) -> None:
    root = "source-registry.yml"
    if not _text(data.get("work_id")):
        errors.append(f"{root}.work_id: expected a nonempty collection identifier")
    work_ranges: dict[str, tuple[int, int]] = {}
    work_ids: set[str] = set()
    range_owners: dict[int, str] = {}
    for position, item in enumerate(_objects(data, "works", root, errors), 1):
        prefix = f"{root}.works[{position}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix}: expected a mapping")
            continue
        source_id = item.get("id")
        first, last = item.get("chapter_start"), item.get("chapter_end")
        if not _text(item.get("independence_group")):
            errors.append(f"{prefix}.independence_group: expected a nonempty string")
        if not _text(source_id):
            errors.append(f"{prefix}.id: expected a nonempty string")
            continue
        if source_id in work_ids:
            errors.append(f"{prefix}.id: duplicate source {source_id!r}")
            continue
        work_ids.add(source_id)
        if not (_whole(first) and _whole(last) and first in CHAPTERS and last in CHAPTERS and first <= last):
            errors.append(f"{prefix}: invalid chapter_start/chapter_end; expected 1 <= start <= end <= 37")
            continue
        work_ranges[source_id] = (first, last)
        for chapter in range(first, last + 1):
            if chapter in range_owners:
                errors.append(f"{prefix}: chapter {chapter} already covered by {range_owners[chapter]!r}")
            else:
                range_owners[chapter] = source_id
    if CHAPTERS - range_owners.keys():
        missing = ", ".join(map(str, sorted(CHAPTERS - range_owners.keys())))
        errors.append(f"{root}.works: chapter ranges leave gaps: {missing}")

    seen: set[int] = set()
    page_sum = 0
    for position, item in enumerate(_objects(data, "chapters", root, errors), 1):
        prefix = f"{root}.chapters[{position}]"
        if not isinstance(item, dict):
            errors.append(f"{prefix}: expected a mapping")
            continue
        chapter, source_id, pages = item.get("chapter"), item.get("source_id"), item.get("pdf_pages")
        _local_reading(repo, item.get("reading_path"), f"{prefix}.reading_path", require_paths, errors)
        if not _whole(pages) or pages < 1:
            errors.append(f"{prefix}.pdf_pages: expected a positive integer")
        else:
            page_sum += pages
        if not _whole(chapter) or chapter not in CHAPTERS:
            errors.append(f"{prefix}.chapter: expected an integer from 1 to 37")
            continue
        if chapter in seen:
            errors.append(f"{prefix}.chapter: duplicate chapter {chapter}")
        seen.add(chapter)
        if not _text(source_id) or source_id not in work_ranges:
            errors.append(f"{prefix}.source_id: unknown source {source_id!r}")
        else:
            first, last = work_ranges[source_id]
            if not first <= chapter <= last:
                errors.append(f"{prefix}.source_id: chapter {chapter} not in range {first}–{last} for {source_id!r}")
    if CHAPTERS - seen:
        missing = ", ".join(map(str, sorted(CHAPTERS - seen)))
        errors.append(f"{root}.chapters: missing chapters: {missing}")
    if page_sum != PDF_PAGES:
        errors.append(f"{root}.chapters: expected {PDF_PAGES} PDF pages total, got {page_sum}")


def validate(repo_root: Path, *, require_reading_paths: bool = False) -> list[str]:
    """Return errors; an empty result means only the configured checks passed."""
    errors: list[str] = []
    try:
        repo = repo_root.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        return [f"repository root is not accessible: {repo_root!s}: {exc}"]
    if not repo.is_dir():
        return [f"repository root is not a directory: {repo_root!s}"]
    taxonomy = _load(repo / "system" / "taxonomy.yml", errors)
    registry = _load(repo / "system" / "source-registry.yml", errors)
    if taxonomy is not None:
        _taxonomy(taxonomy, errors)
    if registry is not None:
        _sources(registry, repo, require_reading_paths, errors)
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--require-reading-paths",
        action="store_true",
        help="require each reading_path to be supplied and resolve to a local file inside the repository",
    )
    args = parser.parse_args(argv)
    errors = validate(args.repo_root, require_reading_paths=args.require_reading_paths)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    mode = "including local reading file existence" if args.require_reading_paths else "without checking local reading file existence"
    print(f"Structural checks passed: 15 classes, 37 chapters, 1573 declared PDF pages ({mode}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
