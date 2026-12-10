# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Upload notebooks/ to marimohub, as CI would on the server: `just push-notebooks`.

Creates what is missing: the geotech-hub project, its Postgres integration for the
database in .env, and a push-mode git notebook for each marimo notebook in
notebooks/. Then uploads the notebooks/ folder as it is in the working tree,
uncommitted changes included, to every one of those notebooks.

The upload is labeled with a commit: HEAD when notebooks/ matches it, otherwise a
commit built from the working tree with fixed dates, so an unchanged folder gives
the same commit and the hub makes no new version.
"""

import os
import subprocess
import tempfile
from pathlib import Path

from api_client import REPO_ROOT, MarimohubApiClient, read_dotenv

NOTEBOOKS_FOLDER = "notebooks"
PROJECT_NAME = "geotech-hub"
GITHUB_REPO = "scheldestromen/geotech-hub"
GITHUB_BRANCH = "main"
POSTGRES_INTEGRATION_NAME = "geotech"


def find_or_create_project(marimohub: MarimohubApiClient) -> str:
    for project in marimohub.list_all("/projects"):
        if project["name"] == PROJECT_NAME:
            return project["id"]
    project = marimohub.request(
        "POST",
        "/projects",
        {"name": PROJECT_NAME, "description": "Geotechnical data in PostGIS"},
    )
    print(f"created project {PROJECT_NAME}")
    return project["id"]


def ensure_postgres_integration(
    marimohub: MarimohubApiClient, project_id: str, settings: dict[str, str]
):
    """Create the integration once. Change it later in the hub's Integrations page."""
    integrations = marimohub.list_all(f"/projects/{project_id}/integrations")
    if any(i["name"] == POSTGRES_INTEGRATION_NAME for i in integrations):
        return
    marimohub.request(
        "POST",
        f"/projects/{project_id}/integrations",
        {
            "kind": "postgres",
            "name": POSTGRES_INTEGRATION_NAME,
            # Kernels share a Docker network with PostGIS: no TLS on that hop.
            "config": {
                "host": "postgis",
                "port": 5432,
                "database": settings["POSTGRES_DB"],
                "username": settings["POSTGRES_USER"],
                "password": settings["POSTGRES_PASSWORD"],
                "ssl": {"mode": "disable"},
            },
        },
    )
    print(f"created Postgres integration {POSTGRES_INTEGRATION_NAME}")


def git(*args: str, env=None) -> str:
    result = subprocess.run(
        ["git", *args], cwd=REPO_ROOT, env=env, check=True, capture_output=True
    )
    return result.stdout.decode().strip()


def snapshot_notebooks_folder() -> tuple[str, bytes]:
    """The commit that labels the working tree's notebooks/, and that tree as tar.gz."""
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        git("add", "--all", "--", NOTEBOOKS_FOLDER, env=env)
        tree = git("write-tree", f"--prefix={NOTEBOOKS_FOLDER}/", env=env)
    head = git("rev-parse", "HEAD")
    committed_tree = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"HEAD:{NOTEBOOKS_FOLDER}"],
        cwd=REPO_ROOT,
        capture_output=True,
    ).stdout.decode().strip()
    if tree == committed_tree:
        commit = head
    else:
        fixed_date = "1970-01-01T00:00:00Z"
        env = {
            **os.environ,
            "GIT_AUTHOR_DATE": fixed_date,
            "GIT_COMMITTER_DATE": fixed_date,
        }
        commit = git(
            "commit-tree", tree, "-p", head, "-m", "Uncommitted notebooks/", env=env
        )
    archive = subprocess.run(
        ["git", "archive", "--format=tar.gz", tree],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    ).stdout
    return commit, archive


def marimo_notebooks() -> list[Path]:
    folder = REPO_ROOT / NOTEBOOKS_FOLDER
    return sorted(
        path
        for path in folder.rglob("*.py")
        if "marimo.App(" in path.read_text(encoding="utf-8")
    )


def sync_credentials(
    marimohub: MarimohubApiClient,
    project_id: str,
    notebook_path: Path,
    hub_notebooks: dict[str, str],
):
    """Create the notebook, or rotate its sync token: the hub shows a token only once."""
    title = notebook_path.stem
    entry_notebook = notebook_path.relative_to(REPO_ROOT / NOTEBOOKS_FOLDER).as_posix()
    if title in hub_notebooks:
        return marimohub.request(
            "POST",
            f"/projects/{project_id}/notebooks/{hub_notebooks[title]}/sync-token/rotate",
        )
    created = marimohub.request(
        "POST",
        f"/projects/{project_id}/notebooks/git",
        {
            "title": title,
            "description": f"{NOTEBOOKS_FOLDER}/{entry_notebook} in {GITHUB_REPO}",
            "repo": GITHUB_REPO,
            "branch": GITHUB_BRANCH,
            "root_path": NOTEBOOKS_FOLDER,
            "entry_notebook": entry_notebook,
            "sync_mode": "push",
        },
    )
    print(f"created notebook {title}")
    return created


def push_notebooks(marimohub: MarimohubApiClient, settings: dict[str, str]):
    project_id = find_or_create_project(marimohub)
    ensure_postgres_integration(marimohub, project_id, settings)

    commit, archive = snapshot_notebooks_folder()
    hub_notebooks = {
        notebook["title"]: notebook["id"]
        for notebook in marimohub.list_all(f"/projects/{project_id}/notebooks")
    }
    for notebook_path in marimo_notebooks():
        credentials = sync_credentials(marimohub, project_id, notebook_path, hub_notebooks)
        result = marimohub.request(
            "POST",
            credentials["sync_url"],
            archive,
            bearer=credentials["sync_token"],
            headers={
                "Content-Type": "application/gzip",
                "X-Marimohub-Repo": GITHUB_REPO,
                "X-Marimohub-Branch": GITHUB_BRANCH,
                "X-Marimohub-Root-Path": NOTEBOOKS_FOLDER,
                "X-Marimohub-Commit": commit,
                "X-Marimohub-Archive-Format": "tar.gz",
            },
        )
        state = "new version" if result.get("synced") else "unchanged"
        print(f"{notebook_path.stem}: {state} at {commit[:12]}")


if __name__ == "__main__":
    settings = read_dotenv()
    push_notebooks(MarimohubApiClient.from_settings(settings), settings)
