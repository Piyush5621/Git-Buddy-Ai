"""Evaluation dataset loader and controlled repository fixture builders."""
import hashlib
import json
from pathlib import Path

FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "test_cases.json"

REQUIRED_CASE_KEYS = {
    "id",
    "title",
    "description",
    "target_file",
    "requires_cross_file",
    "original_source",
    "modified_source",
    "pr_diff",
    "related_files",
    "expected_findings",
}


def load_test_cases(case_ids: list[str] | None = None) -> list[dict]:
    """Load Phase 5A controlled Python/Django evaluation test cases."""
    raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("test_cases.json must contain a JSON array.")
    wanted = {c.strip().upper() for c in (case_ids or []) if c.strip()}
    cases = []
    for item in raw:
        missing = REQUIRED_CASE_KEYS - set(item.keys())
        if missing:
            raise ValueError(f"Test case {item.get('id', '?')} missing keys: {sorted(missing)}")
        if wanted and item["id"].upper() not in wanted:
            continue
        cases.append(item)
    return cases


def _git_blob_sha(content: str) -> str:
    return hashlib.sha1(content.encode("utf-8")).hexdigest()


def build_incremental_repo_fixture() -> dict[str, dict[str, dict[str, str]]]:
    """
    Build deterministic snapshots for a ~100-file Python repository:
    - commit_a: 100 eligible Python files with cross-module imports
    - commit_b: 5 files modified, 95 unchanged
    - commit_c: same commit SHA as commit_b (no changes)
    - commit_d: 3 added, 2 deleted, 2 renamed (relative to commit_b)
    """
    base_files: dict[str, str] = {
        "core/base.py": (
            "def validate_positive(value: int) -> bool:\n"
            "    return isinstance(value, int) and value > 0\n"
        )
    }
    packages = ["orders", "inventory", "billing", "accounts", "reports"]
    for idx in range(99):
        pkg = packages[idx % len(packages)]
        mod_num = idx // len(packages)
        path = f"{pkg}/module_{mod_num:02d}.py"
        if idx % 3 == 0:
            imp = "from core.base import validate_positive\n\n"
            call = "    return validate_positive(value)\n"
        else:
            prev_pkg = packages[(idx - 1) % len(packages)]
            prev_num = (idx - 1) // len(packages)
            imp = f"from {prev_pkg}.module_{prev_num:02d} import process_{idx - 1}\n\n"
            call = f"    return process_{idx - 1}(value)\n"
        base_files[path] = (
            f"{imp}"
            f"def process_{idx}(value: int) -> bool:\n"
            f"{call}"
        )

    commit_b = dict(base_files)
    modified_paths = [
        "orders/module_00.py",
        "inventory/module_00.py",
        "billing/module_00.py",
        "accounts/module_00.py",
        "reports/module_00.py",
    ]
    for mpath in modified_paths:
        commit_b[mpath] = commit_b[mpath] + "\n# Incremental edit in Scenario B\n"

    commit_d = dict(commit_b)
    # Delete 2 files
    deleted_paths = ["reports/module_18.py", "accounts/module_19.py"]
    for dpath in deleted_paths:
        commit_d.pop(dpath, None)
    # Rename 2 files (preserving content)
    renamed_pairs = [
        ("orders/module_19.py", "orders/module_19_renamed.py"),
        ("inventory/module_19.py", "inventory/module_19_renamed.py"),
    ]
    for old_p, new_p in renamed_pairs:
        if old_p in commit_d:
            commit_d[new_p] = commit_d.pop(old_p)
    # Add 3 new files
    added_paths = ["services/extra_1.py", "services/extra_2.py", "services/extra_3.py"]
    for i, apath in enumerate(added_paths, start=1):
        commit_d[apath] = (
            "from core.base import validate_positive\n\n"
            f"def new_helper_{i}(x: int) -> bool:\n"
            "    return validate_positive(x)\n"
        )

    def _to_blobs(files_map: dict[str, str]) -> dict[str, dict[str, str]]:
        return {
            path: {"content": content, "sha": _git_blob_sha(content)}
            for path, content in sorted(files_map.items())
        }

    return {
        "commit_a": _to_blobs(base_files),
        "commit_b": _to_blobs(commit_b),
        "commit_d": _to_blobs(commit_d),
        "meta": {
            "modified_paths": modified_paths,
            "deleted_paths": deleted_paths,
            "renamed_pairs": renamed_pairs,
            "added_paths": added_paths,
        },
    }
