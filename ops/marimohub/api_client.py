"""Talks to marimohub's API, for the scripts next to this file.

The hub's address comes from MARIMOHUB_APP_BASE_URL in .env, or from MARIMOHUB_URL.
An API token in MARIMOHUB_TOKEN is needed only where the hub signs people in;
the local hub's dev sign-in needs none.
"""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def read_dotenv() -> dict[str, str]:
    settings = {}
    for line in (REPO_ROOT / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            settings[key.strip()] = value.strip()
    return settings


class MarimohubApiClient:
    def __init__(self, base_url: str, api_token: str | None):
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token

    @classmethod
    def from_settings(cls, settings: dict[str, str]) -> "MarimohubApiClient":
        return cls(
            os.environ.get("MARIMOHUB_URL", settings["MARIMOHUB_APP_BASE_URL"]),
            os.environ.get("MARIMOHUB_TOKEN"),
        )

    def request(self, method: str, path: str, body=None, headers=None, bearer=None):
        """The response's data. A path that starts with http is a full URL, not an API path."""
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
        """Every item of a paged list, following its cursor."""
        items, cursor = [], None
        while True:
            page = self.request("GET", path + (f"?cursor={cursor}" if cursor else ""))
            items += page["items"]
            cursor = page.get("next_cursor")
            if not cursor:
                return items
