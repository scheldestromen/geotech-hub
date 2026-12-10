# /// script
# requires-python = ">=3.13"
# dependencies = []
# ///
"""Stop every running notebook session in marimohub: `just down` runs this first.

The hub then removes its kernel containers itself. A kernel container removed
behind the hub's back blocks that notebook for a few minutes after the next start.
"""

from api_client import MarimohubApiClient, read_dotenv


def stop_notebook_sessions(marimohub: MarimohubApiClient):
    for project in marimohub.list_all("/projects"):
        for session in marimohub.list_all(f"/projects/{project['id']}/sessions"):
            marimohub.request(
                "DELETE",
                f"/projects/{project['id']}/notebooks/{session['notebook_id']}"
                f"/sessions/{session['session_id']}?wait=true",
            )
            print(f"stopped session {session['session_id']} of {session['notebook_id']}")


if __name__ == "__main__":
    stop_notebook_sessions(MarimohubApiClient.from_settings(read_dotenv()))
