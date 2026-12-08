"""Centralized file eligibility filtering and resource limits for repository indexing."""
import os
from pathlib import PurePosixPath

MAX_FILE_BYTES = int(os.getenv("INDEX_MAX_FILE_BYTES", "100000"))
MAX_ELIGIBLE_FILES = int(os.getenv("INDEX_MAX_ELIGIBLE_FILES", "150"))
MAX_TOTAL_SOURCE_BYTES = int(os.getenv("INDEX_MAX_TOTAL_BYTES", "2000000"))
MAX_AST_NODES = int(os.getenv("INDEX_MAX_AST_NODES", "15000"))

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".github",
        "node_modules",
        "venv",
        ".venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "vendor",
        ".next",
        "coverage",
        ".tox",
        ".eggs",
        "site-packages",
        "target",
        "out",
    }
)

EXCLUDED_EXTENSIONS = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp",
        ".mp4", ".mov", ".avi", ".mkv", ".mp3", ".wav", ".ogg",
        ".pdf", ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
        ".whl", ".egg", ".so", ".dll", ".dylib", ".exe", ".bin", ".o", ".a",
        ".pyc", ".pyo", ".pyd", ".class", ".jar", ".war",
        ".woff", ".woff2", ".ttf", ".eot", ".otf",
        ".sqlite", ".sqlite3", ".db", ".map",
        ".pem", ".key", ".p12", ".pfx", ".crt", ".cer", ".jks", ".keystore",
        ".lock",
    }
)

EXCLUDED_FILENAMES = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pipfile.lock",
        "composer.lock",
        "gemfile.lock",
        "bun.lockb",
        "id_rsa",
        "id_ed25519",
        "id_dsa",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".htpasswd",
        "credentials.json",
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
    }
)

LANGUAGE_BY_EXT = {
    ".py": "python",
    ".pyw": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".go": "go",
    ".rb": "ruby",
    ".php": "php",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".rs": "rust",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".swift": "swift",
    ".sql": "sql",
    ".sh": "shell",
    ".bash": "shell",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".md": "markdown",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "scss",
    ".xml": "xml",
}


def detect_language(path: str) -> tuple[str, str]:
    name = PurePosixPath(path).name.lower()
    ext = PurePosixPath(name).suffix
    if name == "dockerfile" or name.startswith("dockerfile."):
        return ext, "dockerfile"
    return ext, LANGUAGE_BY_EXT.get(ext, "text")


def is_sensitive_filename(name_lower: str) -> bool:
    if name_lower == ".env" or name_lower.startswith(".env."):
        return True
    if name_lower in EXCLUDED_FILENAMES:
        return True
    if name_lower.startswith("service-account") and name_lower.endswith(".json"):
        return True
    if ("secret" in name_lower or "credential" in name_lower) and name_lower.endswith(
        (".json", ".yaml", ".yml", ".toml", ".ini", ".cfg")
    ):
        return True
    return False


def evaluate_file_path(path: str, size_bytes: int | None = None) -> dict:
    """Return eligibility decision, reason, extension, and detected language."""
    clean = (path or "").strip().lstrip("/")
    if not clean or ".." in PurePosixPath(clean).parts:
        return {"eligible": False, "reason": "invalid_path", "extension": "", "language": ""}

    parts = PurePosixPath(clean).parts
    if any(part.lower() in EXCLUDED_DIRS or part.lower().endswith(".egg-info") for part in parts[:-1]):
        return {"eligible": False, "reason": "excluded_directory", "extension": "", "language": ""}

    name_lower = parts[-1].lower()
    ext, language = detect_language(clean)

    if is_sensitive_filename(name_lower):
        return {"eligible": False, "reason": "sensitive_file", "extension": ext, "language": language}

    if name_lower.endswith((".min.js", ".min.css", ".bundle.js", ".chunk.js")):
        return {"eligible": False, "reason": "minified_or_generated", "extension": ext, "language": language}

    if ext in EXCLUDED_EXTENSIONS:
        return {"eligible": False, "reason": "excluded_extension", "extension": ext, "language": language}

    if size_bytes is not None and size_bytes > MAX_FILE_BYTES:
        return {"eligible": False, "reason": "exceeds_file_size_limit", "extension": ext, "language": language}

    return {"eligible": True, "reason": "", "extension": ext, "language": language}


def decode_text_content(raw_bytes: bytes) -> str | None:
    """Decode UTF-8 text; return None for binary or non-UTF-8 content."""
    if b"\x00" in raw_bytes:
        return None
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return None
