"""Safe local Git repository initialization, remote configuration, and private repo authentication."""

from pathlib import Path

from github_activity_generator.exceptions import RepositoryConflictError
from github_activity_generator.git.safety import ensure_git_installed, inspect_repo_safety, run_git


def build_authenticated_url(remote_url: str, token: str | None = None) -> str:
    """Inject an authentication token into an HTTPS GitHub remote URL for private repository operations."""
    if not token or not remote_url:
        return remote_url
    if not (remote_url.startswith("https://") or remote_url.startswith("http://")):
        return remote_url

    protocol, remainder = remote_url.split("://", 1)
    if "@" in remainder:
        remainder = remainder.split("@", 1)[1]
    return f"{protocol}://x-access-token:{token}@{remainder}"


def set_remote_url(repo_path: Path, remote_name: str, remote_url: str) -> None:
    """Set or update remote URL for a repository."""
    ensure_git_installed()
    run_git(["remote", "set-url", remote_name, remote_url], cwd=repo_path)


def initialize_local_repository(
    repo_path: Path,
    *,
    remote_url: str | None = None,
    branch: str = "main",
    token: str | None = None,
) -> Path:
    """Initialize a local Git repository safely without overwriting existing remotes or files."""
    ensure_git_installed()
    repo_path.mkdir(parents=True, exist_ok=True)
    status = inspect_repo_safety(repo_path)

    if not status.is_git_repo:
        run_git(["init", "-b", branch], cwd=repo_path)

    if remote_url:
        effective_url = build_authenticated_url(remote_url, token) if token else remote_url
        current_remote = inspect_repo_safety(repo_path).remote_url
        if current_remote is None:
            run_git(["remote", "add", "origin", effective_url], cwd=repo_path)
        elif current_remote != effective_url:
            # Check if difference is only due to token embedding for private repo
            unauth_current = current_remote.split("@")[-1] if "@" in current_remote else current_remote
            unauth_new = effective_url.split("@")[-1] if "@" in effective_url else effective_url
            if unauth_current.rstrip("/") == unauth_new.rstrip("/"):
                set_remote_url(repo_path, "origin", effective_url)
            else:
                raise RepositoryConflictError(
                    f"Existing 'origin' remote ({current_remote}) differs from '{remote_url}'."
                )

    return repo_path


def clone_repository(
    remote_url: str,
    target_dir: Path,
    *,
    token: str | None = None,
) -> Path:
    """Clone a GitHub repository (public or private) into target_dir if it does not already exist."""
    ensure_git_installed()
    if target_dir.exists() and any(target_dir.iterdir()):
        raise RepositoryConflictError(
            f"Target directory '{target_dir}' already exists and is not empty."
        )
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    effective_url = build_authenticated_url(remote_url, token) if token else remote_url
    run_git(["clone", effective_url, str(target_dir)], cwd=target_dir.parent)
    return target_dir
