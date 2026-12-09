import base64
import os
import re


import requests

from .file_filter import evaluate_file_path


def _safe_github_request(method, url, **kwargs):
    return requests.request(method, url, allow_redirects=False, **kwargs)

SKIP_EXTENSIONS = frozenset(
    {
        ".lock",
        ".min.js",
        ".min.css",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".otf",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".map",
    }
)

SKIP_PREFIXES = (
    "node_modules/",
    "dist/",
    "build/",
    "vendor/",
    ".yarn/",
    "coverage/",
    ".next/",
    "__pycache__/",
)

SKIP_FILENAMES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "composer.lock",
        "Gemfile.lock",
        "Pipfile.lock",
        "poetry.lock",
        "bun.lockb",
    }
)

MAX_FILES = 8
MAX_PATCH_CHARS = 8_000
MAX_LINE_LENGTH = 500


class PullRequestFiles(list):
    """Selected review inputs and a bounded manifest of changed paths."""
    def __init__(self):
        super().__init__()
        self.manifest = {}


def fetch_pr_files(pr_url: str, token: str | None = None) -> tuple[list[dict], bool]:
    """
    Fetch reviewable file patches from a public or private GitHub pull request.
    Returns patches and whether GitHub or local limits restricted coverage.
    Raises ValueError with a user-readable message on expected errors.
    """
    match = re.fullmatch(
        r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?",
        pr_url.strip(),
    )
    if not match or match[2] in (".", ".."):
        raise ValueError(
            "Invalid GitHub PR URL. Expected: https://github.com/owner/repo/pull/123"
        )
    owner, repo, number = match.group(1), match.group(2), match.group(3)

    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    effective_token = (token or "").strip()
    if effective_token:
        headers["Authorization"] = f"Bearer {effective_token}"

    result = PullRequestFiles()
    limited = False
    total = 0
    for page in range(1, 31):
        resp = _safe_github_request(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}/files",
            headers=headers,
            params={"per_page": 100, "page": page},
            timeout=20,
        )
        if resp.status_code == 404:
            raise ValueError("PR not found or repository is private.")
        if resp.status_code == 403 and (resp.headers.get("X-RateLimit-Remaining") == "0" or "Retry-After" in resp.headers):
            resp.raise_for_status()
        if resp.status_code == 403:
            raise ValueError(
                "GitHub denied access to this pull request. Reconnect GitHub with repository access."
            )
        resp.raise_for_status()
        batch: list[dict] = resp.json()
        total += len(batch)
        for f in batch:
            filename: str = f.get("filename", "")
            patch: str = f.get("patch") or ""

            if not filename or len(filename) > 255:
                continue
            details = {key: f[key] for key in ("status", "previous_filename", "additions", "deletions") if key in f}
            result.manifest[filename] = {**details, "omitted": "excluded_file" if patch else "patch_unavailable"}
            if len(result) >= MAX_FILES:
                result.manifest[filename]["omitted"] = "file_limit"
                continue
            if not patch:
                continue

            if not evaluate_file_path(filename)["eligible"] or os.path.basename(filename) in SKIP_FILENAMES:
                continue

            if any(filename.startswith(prefix) for prefix in SKIP_PREFIXES):
                continue

            if filename.lower().endswith(tuple(SKIP_EXTENSIONS)):
                continue

            if any(len(line) > MAX_LINE_LENGTH for line in patch.splitlines()):
                continue

            if isinstance(details.get("additions"), int) and isinstance(details.get("deletions"), int):
                lines = patch.splitlines()
                if (sum(line.startswith("+") for line in lines) < details["additions"]
                    or sum(line.startswith("-") for line in lines) < details["deletions"]):
                    details["truncated"] = True
                    limited = True
            if len(patch) > MAX_PATCH_CHARS:
                limited = True
                details["truncated"] = True
                patch = patch[:MAX_PATCH_CHARS].rsplit("\n", 1)[0]
            result.manifest[filename] = details
            result.append({"filename": filename, "patch": patch, **details})

        if not resp.links.get("next"):
            break
        if len(result) >= MAX_FILES:
            limited = True
            break
    return result, limited or bool(resp.links.get("next")) or len(result) < total


class CommentAccessDenied(ValueError):
    pass


def post_review_status(repository, sha, state, description, token):
    response = _safe_github_request(
        "POST", f"https://api.github.com/repos/{repository}/statuses/{sha}",
        headers=_github_headers(token), timeout=10,
        json={"context": "GitBuddy Review", "state": state, "description": description},
    )
    response.raise_for_status()


def post_pr_comment(
    owner: str, repo: str, pull_number: int, comment_markdown: str, token: str | None = None
) -> dict:
    """
    Posts a review comment to the specified pull request.
    The caller supplies the credential authorized for this repository.
    """
    effective_token = (token or "").strip()
    if not effective_token:
        raise ValueError("GitHub token is required to post automated comments.")

    url = f"https://api.github.com/repos/{owner}/{repo}/issues/{pull_number}/comments"
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {effective_token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    resp = _safe_github_request("POST", url, headers=headers, json={"body": comment_markdown}, timeout=20)
    if resp.status_code == 404:
        raise CommentAccessDenied("PR unavailable to installation.")
    if resp.status_code in (401, 403) and resp.headers.get("X-RateLimit-Remaining") != "0" and "Retry-After" not in resp.headers:
        raise CommentAccessDenied("Reconnect GitHub with permission to comment on this repository.")
    resp.raise_for_status()
    return resp.json()


def format_review_markdown(summary: str, issues: list[dict], review=None) -> str:
    """
    Formats the AI review results into clean GitHub Flavored Markdown.
    """
    lines = [
        "## GitBuddy AI review",
        "",
        f"**Summary:** {summary}",
        "",
    ]

    if review:
        from collections import Counter
        counts = Counter(issue.get("severity", "unknown") for issue in issues)
        lines.extend([
            f"Reviewed commit `{review.commit_sha or 'unavailable'}` · {review.status} · {review.context_mode}",
            f"{len(review.patches or {})} files reviewed · {len(issues)} findings"
            + (" · " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) if counts else ""),
            "",
        ])
    if not issues:
        lines.append("No findings recorded for the reviewed input.")
        return "\n".join(lines)

    lines.append(f"### ⚠️ Identified Findings ({len(issues)}):")
    lines.append("")

    for idx, issue in enumerate(issues, start=1):
        sev = issue.get("severity", "medium").upper()
        cat = issue.get("category", "General")
        file = issue.get("file") or "General"
        line_num = issue.get("line")
        line_str = f"Line {line_num}" if line_num else "File-level"

        badge_emoji = "🔴" if sev == "HIGH" else "🟡" if sev == "MEDIUM" else "🟢"

        lines.append(f"#### {badge_emoji} {idx}. `{sev}` [{cat}] — `{file}` ({line_str})")
        lines.append(f"**Problem:** {issue.get('problem', '')}")
        lines.append("")
        lines.append(f"> **Why it matters:** {issue.get('why_it_matters', '')}")
        lines.append("")

        for evidence in issue.get("supporting_evidence") or []:
            if evidence.get("dependency_supported") and evidence.get("validation_status") == "verified":
                lines.append(f"Supporting dependency: `{evidence['file']}` (lines {evidence['start_line']}-{evidence['end_line']})")
        suggested_fix = issue.get("suggested_fix", "").strip()
        if suggested_fix:
            lines.append("<details><summary><b>Suggested Fix</b></summary>")
            lines.append("")
            lines.append("```")
            lines.append(suggested_fix)
            lines.append("```")
            lines.append("</details>")
            lines.append("")

    lines.append("---")
    lines.append("*Generated by GitBuddy AI*")
    return "\n".join(lines)


def find_review_comment(repository, number, marker, token):
    """Bounded read-only reconciliation after an uncertain POST."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    identity = _safe_github_request("GET", "https://api.github.com/user", headers=headers, timeout=10)
    identity.raise_for_status()
    author = identity.json()["id"]
    url = f"https://api.github.com/repos/{repository}/issues/{number}/comments"
    for page in range(1, 6):
        response = _safe_github_request("GET", url, headers=headers, timeout=10,
                                        params={"page": page, "per_page": 100})
        response.raise_for_status()
        for comment in response.json():
            if comment["user"]["id"] == author and comment["body"].endswith(marker):
                return comment["id"]
        if not response.links.get("next"):
            break
    return None


class GitHubTransientError(RuntimeError):
    pass


class GitHubAccessError(RuntimeError):
    pass


def _github_headers(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _check_github_response(resp, context: str):
    if resp.status_code in (401, 403, 404):
        if resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
            raise GitHubTransientError(f"GitHub rate limit exceeded during {context}.")
        raise GitHubAccessError(f"GitHub {context} denied or not found ({resp.status_code}).")
    if resp.status_code == 429 or resp.status_code >= 500:
        raise GitHubTransientError(f"GitHub transient error ({resp.status_code}) during {context}.")
    if resp.status_code != 200:
        raise RuntimeError(f"GitHub {context} failed ({resp.status_code}).")


def verify_repo_access(owner: str, repo: str, token: str) -> dict:
    url = f"https://api.github.com/repos/{owner}/{repo}"
    resp = _safe_github_request("GET", url, headers=_github_headers(token), timeout=15)
    _check_github_response(resp, "repository lookup")
    return resp.json()


def resolve_branch_commit(owner: str, repo: str, branch: str, token: str) -> str:
    url = f"https://api.github.com/repos/{owner}/{repo}/branches/{branch}"
    resp = _safe_github_request("GET", url, headers=_github_headers(token), timeout=15)
    _check_github_response(resp, "branch resolution")
    sha = (resp.json().get("commit") or {}).get("sha")
    if not sha:
        raise RuntimeError("Missing commit SHA in branch response.")
    return sha


def fetch_repo_tree(owner: str, repo: str, commit_sha: str, token: str) -> tuple[list[dict], bool]:
    url = f"https://api.github.com/repos/{owner}/{repo}/git/trees/{commit_sha}"
    resp = _safe_github_request("GET", url, headers=_github_headers(token), params={"recursive": "1"}, timeout=20)
    _check_github_response(resp, "tree retrieval")
    data = resp.json()
    return data.get("tree") or [], bool(data.get("truncated", False))


def fetch_blob_content(owner: str, repo: str, blob_sha: str, token: str, max_bytes: int = 100_000) -> bytes:
    url = f"https://api.github.com/repos/{owner}/{repo}/git/blobs/{blob_sha}"
    resp = _safe_github_request("GET", url, headers=_github_headers(token), timeout=15)
    _check_github_response(resp, "blob retrieval")
    data = resp.json()
    size = data.get("size") or 0
    if size > max_bytes:
        raise ValueError("Blob exceeds maximum file size.")
    if data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
        raise ValueError("Unsupported blob encoding.")
    return base64.b64decode(data["content"], validate=False)


def pr_snapshot(pr):
    """Whitelist descriptive fields from a GitHub PR object."""
    def field(obj, key, limit=255):
        value = obj.get(key) if isinstance(obj, dict) else None
        return value[:limit] if isinstance(value, str) else ""

    return {
        "title": field(pr, "title"), "author": field(pr.get("user"), "login"),
        "base_branch": field(pr.get("base"), "ref"), "head_branch": field(pr.get("head"), "ref"),
        "base_sha": field(pr.get("base"), "sha", 64), "head_sha": field(pr.get("head"), "sha", 64),
        "state": "merged" if pr.get("merged") else field(pr, "state", 16),
        "event_timestamp": field(pr, "updated_at", 40),
    }


def fetch_pr_metadata(pr_url: str, token: str | None = None) -> dict:
    """Fetch PR head commit SHA and fork information without altering fetch_pr_files contract."""
    match = re.fullmatch(
        r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)/?",
        pr_url.strip(),
    )
    if not match or match[2] in (".", ".."):
        return {}
    owner, repo, number = match.group(1), match.group(2), match.group(3)
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    effective_token = (token or "").strip()
    if effective_token:
        headers["Authorization"] = f"Bearer {effective_token}"
    try:
        resp = _safe_github_request(
            "GET",
            f"https://api.github.com/repos/{owner}/{repo}/pulls/{number}",
            headers=headers,
            timeout=15,
        )
        if resp.status_code != 200:
            return {}
        data = resp.json()
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    head = data.get("head") or {}
    base = data.get("base") or {}
    head_repo = ((head.get("repo") or {}).get("full_name") or "").lower()
    base_repo = ((base.get("repo") or {}).get("full_name") or f"{owner}/{repo}").lower()
    return {
        **pr_snapshot(data),
        "changed_files": data.get("changed_files"), "additions": data.get("additions"), "deletions": data.get("deletions"),
        "head_repo": head_repo,
        "base_repo": base_repo,
        "is_fork": bool(head_repo and head_repo != base_repo),
    }


def extract_changed_files_from_patches(files: list[dict]) -> list[dict]:
    """Extract changed new-file line numbers from unified diff patches (skipping deleted '-' lines)."""
    from .gemini import added_lines

    changed = []
    for item in files or []:
        path = item.get("filename", "")
        patch = item.get("patch") or ""
        if not path:
            continue
        additions = sorted(added_lines(patch).keys())
        status = (item.get("status") or "modified").lower()
        if status == "removed":
            changed.append({"path": path, "change_type": "deleted", "lines": []})
        elif status == "added":
            changed.append({"path": path, "change_type": "added", "lines": additions})
        else:
            changed.append({"path": path, "change_type": "modified", "lines": additions})
    return changed


def post_pr_inline_comment(
    owner: str,
    repo: str,
    pr_number: int,
    commit_sha: str,
    path: str,
    line: int,
    body: str,
    token: str,
) -> dict:
    """Post a single line-anchored inline PR review comment."""
    url = f"https://api.github.com/repos/{owner}/{repo}/pulls/{pr_number}/comments"
    headers = _github_headers(token)
    payload = {
        "commit_id": commit_sha,
        "path": path,
        "line": line,
        "side": "RIGHT",
        "body": body,
    }
    resp = _safe_github_request("POST", url, headers=headers, json=payload, timeout=15)
    resp.raise_for_status()
    return resp.json()


def find_inline_comment(repository: str, pr_number: int, marker: str, token: str) -> int | None:
    """Bounded read-only reconciliation for inline PR review comments."""
    headers = _github_headers(token)
    identity = _safe_github_request("GET", "https://api.github.com/user", headers=headers, timeout=10)
    identity.raise_for_status()
    author = identity.json()["id"]
    url = f"https://api.github.com/repos/{repository}/pulls/{pr_number}/comments"
    for page in range(1, 4):
        resp = _safe_github_request("GET", url, headers=headers, timeout=10, params={"page": page, "per_page": 100})
        resp.raise_for_status()
        for comment in resp.json():
            if comment.get("user", {}).get("id") == author and marker in (comment.get("body") or ""):
                return int(comment["id"])
        if not resp.links.get("next"):
            break
    return None
