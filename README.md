# geotech-hub
Marimohub + PostGIS for managing geotechnical data: boreholes, CPTs, ground models, geotech design models, etc.

```
geotech-hub/
├── README.md
├── compose.yaml         # marimohub + postgis
├── .env.example
├── db/
│   ├── schema.sql       # generated from migrations/ by dump_schema.sh
│   ├── migrations/      # 001_create_source_gi_egm.sql, 002_… applied in order by dbmate
│   ├── dump_schema.sh
│   └── seed/            # script that populates a dev database from a publicly published dataset. DuckLake for now.
├── docs/
│   ├── agents/          # agent-specific notes
│   └── site/            # GitHub Pages: overview, schema & notebook docs
├── notebooks/           # git-synced into marimohub
└── ops/
    ├── marimohub/
    │   ├── Dockerfile                 # the hub's image: marimohub plus the docker CLI
    │   ├── api_client.py              # talks to marimohub's API, for the two scripts below
    │   ├── push_notebooks.py          # just push-notebooks
    │   └── stop_notebook_sessions.py  # just down runs it first
    └── backup.sh        # pg_dump → R2
```

## Run it locally

The local stack has the same shape as the server: [marimohub](https://marimohub.docs.marimo.io/) with one Docker container per notebook kernel, next to PostGIS. Only the settings in `.env` differ: locally, everyone is signed in as one dev user.

You need [Docker](https://docs.docker.com/engine/install/), [uv](https://docs.astral.sh/uv/) and [just](https://just.systems/). On Windows, Docker Engine runs inside WSL, and `just` calls it there.

1. Copy `.env.example` to `.env`. Fill in `POSTGRES_PASSWORD`, and generate `MARIMOHUB_SECRETS_KEK` and `MARIMOHUB_AUTH_SESSION_SECRET` with `openssl rand -base64 32`.
2. `just up` starts PostGIS, applies the migrations in `db/migrations/` that the database lacks, and starts marimohub.
3. `just push-notebooks` pushes `notebooks/` into the hub, uncommitted changes included. On its first run it also creates the `geotech-hub` project and its `geotech` Postgres integration, which gives every notebook the database connection settings. Run it again after you change a notebook.
4. Open <http://localhost:3000>. A notebook connects to the database with `sqlalchemy.create_engine("postgresql+psycopg2://")`, as `notebooks/geotech_database.py` does.

`just down` stops both. The database and the hub's notebooks stay in Docker volumes. To start from an empty database, run `docker compose down -v` (`wsl docker compose down -v` on Windows), then `just up`. This also deletes the hub's notebooks; `just push-notebooks` puts them back. psql, QGIS or DBeaver reach the database at `localhost:5432`.

An edit made in the hub stays in the hub. Copy it into `notebooks/` to keep it.

`just backup` dumps the database with `pg_dump` and uploads the dump to the R2 folder that `BACKUP_REMOTE` in `.env` names, in a subfolder named after the machine; `ops/backup.sh` says how to restore one.

## Update the software

[Renovate](https://docs.renovatebot.com/) opens a pull request when there is a new version of marimohub, marimo, PostGIS, dbmate, rclone, the Docker CLI or a GitHub Action. `renovate.json` holds its settings.

1. Read the release notes in the pull request, then merge it.
2. `just update` pulls the commit and the new images, and restarts the stack on them.
3. If it says that the notebook image changed, copy that line into your `.env` and run `just up`.
4. After a PostGIS update, run `SELECT postgis_extensions_upgrade();` in the database. The new image doesn't upgrade an existing database by itself.
5. Open a notebook and save it, to check that the hub still works.

Upgrading to a new major version of Postgres is done by hand, because it cannot read the old version's data: dump the database, start the new version on an empty volume, and restore the dump.

## Change the schema

The migrations in `db/migrations/` are the schema, run in order by [dbmate](https://github.com/amacneil/dbmate). Each one is a SQL file with a `-- migrate:up` section that makes a change and a `-- migrate:down` section that undoes it. Rows that every database needs, such as the soil names in lookup tables, go into a migration too.

1. `just new-migration add_borehole` starts `db/migrations/002_add_borehole.sql`, numbered after the last migration.
2. `just migrate` applies it to the local database, then runs `just generate-schema`.
3. `just generate-schema` regenerates `db/schema.sql` and the schema diagram in `docs/`. It builds a scratch database from the migrations alone and dumps it with `pg_dump`, so `schema.sql` never contains anything that only the local database has. Commit the generated files with the migration.

`just rollback` runs the latest migration's `migrate:down` against the local database. Never edit a migration that has run on the server: write a new one. Never edit `db/schema.sql` by hand either.

If two branches both add a migration with the same number, dbmate refuses to run with "duplicate migration version", and `just up` stops. Renumber the one that hasn't run on the server yet.

On Windows, WSL stops its Linux distro 15 seconds after the last WSL terminal closes, and Docker stops with it. To keep the stack running, add this to `%USERPROFILE%\.wslconfig`, then run `wsl --shutdown`:

```ini
[general]
instanceIdleTimeout=-1

[wsl2]
vmIdleTimeout=-1
```
