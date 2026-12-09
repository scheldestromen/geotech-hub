# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Manage geotech-hub's notebooks in marimohub through its API.

uv run ops/hub.py sync
    Push notebooks/ into the hub, as CI would on the server. Creates what is
    missing: the geotech-hub project, its Postgres integration for the database
    in .env, and a push-mode git notebook for each marimo notebook in notebooks/.
    Then uploads the notebooks/ folder as it is in the working tree, uncommitted
    changes included, to every one of those notebooks.

    The upload is labeled with a commit: HEAD when notebooks/ matches it,
    otherwise a commit built from the working tree with fixed dates, so an
    unchanged folder gives the same commit and the hub makes no new version.

uv run ops/hub.py end-sessions
    End every running notebook session, so the hub stops its kernel containers
    itself before the stack goes down. A kernel removed behind the hub's back
    blocks that notebook for a few minutes after the next start.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NOTEBOOKS_FOLDER = "notebooks"
PROJECT_NAME = "geotech-hub"
GITHUB_REPO = "scheldestromen/geotech-hub"
GITHUB_BRANCH = "main"
POSTGRES_INTEGRATION_NAME = "geotech"


def read_dotenv(path: Path) -> dict[str, str]:
    settings = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            settings[key.strip()] = value.strip()
    return settings


class HubClient:
    def __init__(self, base_url: str, api_token: str | None):
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token

    def request(self, method: str, path: str, body=None, headers=None, bearer=None):
        url = path if path.startswith("http") else f"{self.base_url}/api/v1{path}"
        headers = dict(headers or {})
        token = bearer or self.api_token
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request) as response:
                payload = response.read()
                return json.loads(payload).get("data") if payload else None
        except urllib.error.HTTPError as error:
            sys.exit(f"{method} {url} failed with {error.code}: {error.read().decode()}")
        except urllib.error.URLError as error:
            sys.exit(f"Cannot reach marimohub at {self.base_url}: {error.reason}")

    def list_all(self, path: str) -> list[dict]:
        items, cursor = [], None
        while True:
            page = self.request("GET", path + (f"?cursor={cursor}" if cursor else ""))
            items += page["items"]
            cursor = page.get("next_cursor")
            if not cursor:
                return items


def find_or_create_project(hub: HubClient) -> str:
    for project in hub.list_all("/projects"):
        if project["name"] == PROJECT_NAME:
            return project["id"]
    project = hub.request(
        "POST",
        "/projects",
        {"name": PROJECT_NAME, "description": "Geotechnical data in PostGIS"},
    )
    print(f"created project {PROJECT_NAME}")
    return project["id"]


def ensure_postgres_integration(hub: HubClient, project_id: str, settings: dict[str, str]):
    """Create the integration once. Change it later in the hub's Integrations page."""
    integrations = hub.list_all(f"/projects/{project_id}/integrations")
    if any(i["name"] == POSTGRES_INTEGRATION_NAME for i in integrations):
        return
    hub.request(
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


def sync_credentials(hub: HubClient, project_id: str, notebook_path: Path, hub_notebooks: dict[str, str]):
    """Create the notebook, or rotate its sync token: the hub shows a token only once."""
    title = notebook_path.stem
    entry_notebook = notebook_path.relative_to(REPO_ROOT / NOTEBOOKS_FOLDER).as_posix()
    if title in hub_notebooks:
        return hub.request(
            "POST",
            f"/projects/{project_id}/notebooks/{hub_notebooks[title]}/sync-token/rotate",
        )
    created = hub.request(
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


def sync(hub: HubClient, settings: dict[str, str]):
    project_id = find_or_create_project(hub)
    ensure_postgres_integration(hub, project_id, settings)

    commit, archive = snapshot_notebooks_folder()
    hub_notebooks = {
        notebook["title"]: notebook["id"]
        for notebook in hub.list_all(f"/projects/{project_id}/notebooks")
    }
    for notebook_path in marimo_notebooks():
        credentials = sync_credentials(hub, project_id, notebook_path, hub_notebooks)
        result = hub.request(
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


def end_sessions(hub: HubClient):
    for project in hub.list_all("/projects"):
        for session in hub.list_all(f"/projects/{project['id']}/sessions"):
            hub.request(
                "DELETE",
                f"/projects/{project['id']}/notebooks/{session['notebook_id']}"
                f"/sessions/{session['session_id']}?wait=true",
            )
            print(f"ended session {session['session_id']} of {session['notebook_id']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["sync", "end-sessions"])
    command = parser.parse_args().command

    settings = read_dotenv(REPO_ROOT / ".env")
    hub = HubClient(
        os.environ.get("MARIMOHUB_URL", settings["MARIMOHUB_APP_BASE_URL"]),
        os.environ.get("MARIMOHUB_TOKEN"),
    )
    if command == "sync":
        sync(hub, settings)
    else:
        end_sessions(hub)


if __name__ == "__main__":
    main()
