from __future__ import annotations

import io
import posixpath
import re
import tarfile
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


class RepositoryScanError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class CodeDiscoveryFinding:
    event_name: str
    category: str
    file_path: str
    line_number: int
    language: str
    confidence: float
    evidence: str
    suggested_modules: list[str]


@dataclass(frozen=True, slots=True)
class CodeDiscoveryResult:
    files_scanned: int
    findings: list[CodeDiscoveryFinding]


_ALLOWED_HOSTS = {"api.github.com", "github.com", "codeload.github.com"}
_SOURCE_EXTENSIONS = {
    ".js", ".jsx", ".ts", ".tsx", ".py", ".rb", ".go", ".java", ".kt", ".php", ".cs", ".json", ".yaml", ".yml"
}
_SKIP_PARTS = {".git", "node_modules", "vendor", "dist", "build", ".next", "coverage", "__pycache__"}
_SECRET_EXTENSIONS = {".pem", ".key", ".crt", ".p12", ".pfx"}
_EVENT_NAME = r"[A-Za-z0-9_.:/ -]{1,128}"
_CALL_PATTERN = re.compile(
    rf"(?:track|identify|capture|emit|publish|logEvent|trackEvent)\s*\(\s*[\"'`]({_EVENT_NAME})[\"'`]"
)
_FIELD_PATTERN = re.compile(rf"(?:event|eventName|event_name)\s*[:=]\s*[\"'`]({_EVENT_NAME})[\"'`]")


def validate_github_repository_url(repository_url: str) -> tuple[str, str]:
    parsed = urlparse(repository_url.strip())
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.username or parsed.password:
        raise RepositoryScanError("only public HTTPS GitHub repository URLs are supported")
    if parsed.query or parsed.fragment:
        raise RepositoryScanError("repository URL cannot contain a query or fragment")
    segments = [segment for segment in parsed.path.strip("/").split("/") if segment]
    if len(segments) != 2:
        raise RepositoryScanError("repository URL must have the form https://github.com/owner/repository")
    owner, repository = segments
    repository = repository.removesuffix(".git")
    if not owner or not repository or any(char in owner + repository for char in "\\\n\r"):
        raise RepositoryScanError("repository URL is invalid")
    return owner, repository


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, new_url):  # type: ignore[no-untyped-def]
        parsed = urlparse(new_url)
        if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS:
            raise RepositoryScanError("repository redirect target is not allowed")
        return super().redirect_request(req, fp, code, msg, headers, new_url)


def _download_archive(owner: str, repository: str, ref: str, access_token: str | None) -> bytes:
    if not ref or len(ref) > 256 or any(part == ".." for part in ref.replace("\\", "/").split("/")):
        raise RepositoryScanError("repository ref is invalid")
    url = f"https://api.github.com/repos/{quote(owner)}/{quote(repository)}/tarball/{quote(ref, safe='')}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "dodomeki-read-only-discovery/1.0"}
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    request = Request(url, headers=headers, method="GET")
    opener = build_opener(_SafeRedirectHandler())
    try:
        with opener.open(request, timeout=20) as response:
            content_length = response.headers.get("Content-Length")
            if content_length and int(content_length) > 20 * 1024 * 1024:
                raise RepositoryScanError("repository archive exceeds the 20 MB scan limit")
            payload = response.read(20 * 1024 * 1024 + 1)
    except RepositoryScanError:
        raise
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        raise RepositoryScanError("repository could not be read from GitHub") from exc
    if len(payload) > 20 * 1024 * 1024:
        raise RepositoryScanError("repository archive exceeds the 20 MB scan limit")
    return payload


def _path_is_allowed(path: str, include_paths: list[str]) -> bool:
    normalized = posixpath.normpath(path)
    parts = normalized.split("/")
    if normalized in {".", ".."} or normalized.startswith(("../", "/")) or any(part in _SKIP_PARTS for part in parts):
        return False
    normalized = normalized.removeprefix("./")
    basename = parts[-1].lower()
    if basename in {".env", ".env.local", ".env.production", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}:
        return False
    if any(basename.endswith(extension) for extension in _SECRET_EXTENSIONS):
        return False
    if not any(normalized.lower().endswith(extension) for extension in _SOURCE_EXTENSIONS):
        return False
    if include_paths:
        prefixes = [posixpath.normpath(item.strip("/")) for item in include_paths if item.strip()]
        return any(normalized == prefix or normalized.startswith(prefix + "/") for prefix in prefixes)
    return True


def _classify(event_name: str) -> tuple[str, list[str]]:
    value = event_name.lower()
    if any(token in value for token in ("cancel", "churn", "unsubscribe", "failed_payment", "payment_failed")):
        return "churn", ["churn", "event_discovery"]
    if any(token in value for token in ("purchase", "paid", "subscribe", "subscription_started", "trial", "checkout", "signup")):
        return "conversion", ["conversion", "event_discovery"]
    if any(token in value for token in ("payment", "invoice", "charge", "refund", "revenue", "mrr")):
        return "revenue", ["ltv", "event_discovery"]
    if any(token in value for token in ("login", "onboard", "feature", "session", "activation")):
        return "activation", ["churn", "conversion", "event_discovery"]
    return "generic", ["event_discovery"]


def _language(path: str) -> str:
    extension = posixpath.splitext(path)[1].lower().lstrip(".")
    return {"js": "javascript", "jsx": "javascript", "ts": "typescript", "tsx": "typescript", "py": "python"}.get(extension, extension)


def scan_archive(archive_bytes: bytes, include_paths: list[str] | None = None) -> CodeDiscoveryResult:
    include_paths = include_paths or []
    if len(archive_bytes) > 20 * 1024 * 1024:
        raise RepositoryScanError("repository archive exceeds the 20 MB scan limit")
    findings: list[CodeDiscoveryFinding] = []
    seen: set[tuple[str, str, int]] = set()
    files_scanned = 0
    text_bytes = 0
    try:
        archive = tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz")  # noqa: SIM115 - closed by the context manager below
    except (tarfile.TarError, EOFError) as exc:
        raise RepositoryScanError("GitHub returned an invalid repository archive") from exc
    with archive:
        members = archive.getmembers()
        if len(members) > 5000:
            raise RepositoryScanError("repository contains too many files for a safe scan")
        archive_roots = {
            posixpath.normpath(member.name).split("/", 1)[0]
            for member in members
            if member.name and not posixpath.normpath(member.name).startswith("/")
        }
        archive_root = next(iter(archive_roots)) if len(archive_roots) == 1 else None
        for member in members:
            member_path = posixpath.normpath(member.name)
            if member_path in {".", ".."} or member_path.startswith(("../", "/")):
                continue
            if archive_root and member_path == archive_root:
                continue
            relative_path = member_path[len(archive_root) + 1:] if archive_root and member_path.startswith(archive_root + "/") else member_path
            if not member.isfile() or not _path_is_allowed(relative_path, include_paths):
                continue
            if member.size < 0 or member.size > 200_000 or text_bytes + member.size > 8 * 1024 * 1024:
                continue
            extracted = archive.extractfile(member)
            if extracted is None:
                continue
            content = extracted.read(200_001)
            if len(content) > 200_000:
                continue
            text_bytes += len(content)
            files_scanned += 1
            try:
                source = content.decode("utf-8")
            except UnicodeDecodeError:
                continue
            for line_number, line in enumerate(source.splitlines(), start=1):
                matches = [(match, 0.93, "instrumentation call") for match in _CALL_PATTERN.finditer(line)]
                matches.extend((match, 0.78, "event field") for match in _FIELD_PATTERN.finditer(line))
                for match, confidence, evidence in matches:
                    event_name = match.group(1).strip()
                    category, modules = _classify(event_name)
                    key = (event_name, member.name, line_number)
                    if not event_name or key in seen:
                        continue
                    seen.add(key)
                    findings.append(
                        CodeDiscoveryFinding(
                            event_name=event_name,
                            category=category,
                            file_path=relative_path,
                            line_number=line_number,
                            language=_language(relative_path),
                            confidence=confidence,
                            evidence=evidence,
                            suggested_modules=modules,
                        )
                    )
    return CodeDiscoveryResult(files_scanned=files_scanned, findings=findings[:1000])


def scan_github_repository(
    repository_url: str,
    ref: str = "main",
    include_paths: list[str] | None = None,
    access_token: str | None = None,
) -> CodeDiscoveryResult:
    owner, repository = validate_github_repository_url(repository_url)
    return scan_archive(_download_archive(owner, repository, ref, access_token), include_paths)
