# geotech-hub
Marimohub + PostGIS for managing geotechnical data: boreholes, CPTs, ground models, geotech design models, etc.

```
geotech-hub/
├── README.md
├── compose.yaml         # marimohub + postgis
├── .env.example
├── db/
│   ├── schema.sql       # generated
│   ├── migrations/      # 001_init.sql, 002_sonderingen.sql …
│   └── seed/            # script that populates a dev database from a publicly published dataset. DuckLake for now.
├── docs/
│   ├── agents/          # agent-specific notes
│   └── site/            # GitHub Pages: overview, schema & notebook docs
├── notebooks/           # git-synced into marimohub
└── ops/
    ├── marimohub/       # the hub's image: marimohub plus the docker CLI
    ├── hub.py           # pushes notebooks/ into marimohub, ends its sessions
    └── backup.sh        # pg_dump → R2
```

## Run it locally

The local stack has the same shape as the server: [marimohub](https://marimohub.docs.marimo.io/) with one Docker container per notebook kernel, next to PostGIS. Only the settings in `.env` differ: locally, everyone is signed in as one dev user.

You need [Docker](https://docs.docker.com/engine/install/), [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/). On Windows, Docker Engine runs inside WSL, and `just` calls it there.

1. Copy `.env.example` to `.env`. Fill in `POSTGRES_PASSWORD`, and generate `MARIMOHUB_SECRETS_KEK` and `MARIMOHUB_AUTH_SESSION_SECRET` with `openssl rand -base64 32`.
2. `just up` starts PostGIS and marimohub. The first start applies `db/schema.sql` to an empty database.
3. `just sync` pushes `notebooks/` into the hub, uncommitted changes included. On its first run it also creates the `geotech-hub` project and its `geotech` Postgres integration, which gives every notebook the database connection settings. Run it again after you change a notebook.
4. Open <http://localhost:3000>. A notebook connects to the database with `sqlalchemy.create_engine("postgresql+psycopg2://")`, as `notebooks/geotech_database.py` does.

`just down` stops both. The database and the hub's notebooks stay in Docker volumes. To start from an empty database, which applies `db/schema.sql` again, run `docker compose down -v` (`wsl docker compose down -v` on Windows). This also deletes the hub's notebooks; `just sync` puts them back. psql, QGIS or DBeaver reach the database at `localhost:5432`.

An edit made in the hub stays in the hub. Copy it into `notebooks/` to keep it.

On Windows, WSL stops its Linux distro 15 seconds after the last WSL terminal closes, and Docker stops with it. To keep the stack running, add this to `%USERPROFILE%\.wslconfig`, then run `wsl --shutdown`:

```ini
[general]
instanceIdleTimeout=-1

[wsl2]
vmIdleTimeout=-1
```
