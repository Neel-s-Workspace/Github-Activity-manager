"""Tests for private repository support, authentication injection, and visibility handling."""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from github_activity_generator.git.operations import push_to_remote
from github_activity_generator.git.repository import (
    build_authenticated_url,
    clone_repository,
    initialize_local_repository,
    set_remote_url,
)
from github_activity_generator.git.safety import inspect_repo_safety, run_git
from github_activity_generator.github.contributions import ContributionRetriever
from github_activity_generator.github.profile import fetch_user_profile
from github_activity_generator.github.repositories import RepositoryAPI


class TestPrivateRepositories(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo_dir = Path(self.tmp.name) / "private-repo"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_build_authenticated_url(self) -> None:
        # Standard HTTPS URL
        url = "https://github.com/my-org/my-private-repo.git"
        token = "ghp_secrettoken123"
        auth_url = build_authenticated_url(url, token)
        self.assertEqual(
            auth_url,
            "https://x-access-token:ghp_secrettoken123@github.com/my-org/my-private-repo.git",
        )

        # URL with existing credentials gets cleaned and replaced
        url_with_creds = "https://old-user:old-pass@github.com/my-org/my-private-repo.git"
        auth_url2 = build_authenticated_url(url_with_creds, token)
        self.assertEqual(
            auth_url2,
            "https://x-access-token:ghp_secrettoken123@github.com/my-org/my-private-repo.git",
        )

        # No token or non-HTTP returns unchanged
        self.assertEqual(build_authenticated_url(url, None), url)
        self.assertEqual(build_authenticated_url(url, ""), url)
        git_ssh = "git@github.com:my-org/my-private-repo.git"
        self.assertEqual(build_authenticated_url(git_ssh, token), git_ssh)

    def test_initialize_and_set_remote_with_token(self) -> None:
        raw_url = "https://github.com/test-user/private-repo.git"
        token = "ghp_secrettoken123"

        initialize_local_repository(
            self.repo_dir,
            remote_url=raw_url,
            token=token,
        )
        status = inspect_repo_safety(self.repo_dir)
        self.assertTrue(status.is_git_repo)
        self.assertIn("x-access-token:ghp_secrettoken123@github.com", status.remote_url)

        # Re-initializing with same unauthenticated URL updates/maintains cleanly without conflict
        initialize_local_repository(
            self.repo_dir,
            remote_url=raw_url,
            token="ghp_newtoken456",
        )
        status_updated = inspect_repo_safety(self.repo_dir)
        self.assertIn("x-access-token:ghp_newtoken456@github.com", status_updated.remote_url)

    @patch("github_activity_generator.git.repository.run_git")
    def test_clone_private_repository_injects_token(self, mock_run_git: MagicMock) -> None:
        target = Path(self.tmp.name) / "to-clone"
        clone_repository(
            "https://github.com/org/secret-repo.git",
            target,
            token="ghp_testtoken",
        )
        mock_run_git.assert_called_once()
        args = mock_run_git.call_args[0][0]
        self.assertEqual(args[0], "clone")
        self.assertIn("x-access-token:ghp_testtoken@github.com/org/secret-repo.git", args[1])

    def test_push_to_remote_configures_token_if_needed(self) -> None:
        initialize_local_repository(self.repo_dir)
        run_git(["config", "user.name", "Test User"], cwd=self.repo_dir)
        run_git(["config", "user.email", "test@example.com"], cwd=self.repo_dir)
        run_git(["remote", "add", "origin", "https://github.com/org/secret-repo.git"], cwd=self.repo_dir)

        # Test dry-run with token
        out = push_to_remote(self.repo_dir, confirmed=True, dry_run=True, token="ghp_privatetoken")
        self.assertIn("DRY RUN", out)

    def test_repository_api_visibility_and_custom_repo(self) -> None:
        mock_client = MagicMock()
        mock_client.get.return_value = (
            [
                {
                    "name": "secret-project",
                    "full_name": "org/secret-project",
                    "owner": {"login": "org"},
                    "private": True,
                    "description": "Confidential repo",
                    "html_url": "https://github.com/org/secret-project",
                    "clone_url": "https://github.com/org/secret-project.git",
                    "ssh_url": "git@github.com:org/secret-project.git",
                    "default_branch": "main",
                }
            ],
            {},
        )

        api = RepositoryAPI(mock_client)
        repos = api.list_repositories(per_page=10, visibility="private")
        self.assertEqual(len(repos), 1)
        self.assertTrue(repos[0].private)
        self.assertEqual(repos[0].name, "secret-project")
        mock_client.get.assert_called_with(
            "/user/repos",
            params={
                "sort": "updated",
                "per_page": 10,
                "visibility": "private",
                "affiliation": "owner,collaborator,organization_member",
            },
        )

        # Test get_repository
        mock_client.get.return_value = (
            {
                "name": "secret-project",
                "full_name": "org/secret-project",
                "owner": {"login": "org"},
                "private": True,
                "description": "Confidential repo",
                "html_url": "https://github.com/org/secret-project",
                "clone_url": "https://github.com/org/secret-project.git",
                "ssh_url": "git@github.com:org/secret-project.git",
                "default_branch": "main",
            },
            {},
        )
        repo = api.get_repository("org/secret-project")
        self.assertTrue(repo.private)
        self.assertEqual(repo.full_name, "org/secret-project")

    def test_user_profile_private_repos_parsing(self) -> None:
        mock_client = MagicMock()
        mock_client.get.return_value = (
            {
                "login": "octocat",
                "name": "The Octocat",
                "public_repos": 10,
                "total_private_repos": 25,
                "owned_private_repos": 15,
                "followers": 50,
                "following": 2,
            },
            {"x-oauth-scopes": "read:user, repo"},
        )
        profile = fetch_user_profile(mock_client)
        self.assertEqual(profile.public_repos, 10)
        self.assertEqual(profile.total_private_repos, 25)
        self.assertEqual(profile.owned_private_repos, 15)
        self.assertIn("repo", profile.scopes)

    def test_viewer_query_retrieval(self) -> None:
        mock_client = MagicMock()
        mock_client.graphql.return_value = {
            "viewer": {
                "contributionsCollection": {
                    "restrictedContributionsCount": 10,
                    "contributionCalendar": {
                        "totalContributions": 15,
                        "weeks": [
                            {
                                "contributionDays": [
                                    {"date": "2024-01-15", "contributionCount": 15},
                                ]
                            }
                        ],
                    },
                }
            }
        }
        retriever = ContributionRetriever(mock_client)
        history = retriever.fetch_contributions(
            "octocat",
            date(2024, 1, 15),
            date(2024, 1, 15),
            use_viewer=True,
        )
        self.assertEqual(history.daily_counts["2024-01-15"], 15)
        self.assertEqual(history.restricted_contributions, 10)


if __name__ == "__main__":
    unittest.main()
