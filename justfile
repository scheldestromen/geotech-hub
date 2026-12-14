# Docker runs inside WSL on Windows, natively elsewhere.
docker := if os_family() == "windows" { "wsl docker" } else { "docker" }

# Keeps Git Bash on Windows from turning container paths such as /db/… into Windows paths.
export MSYS_NO_PATHCONV := "1"

# List the recipes by group, in the order you use them
[private]
default:
    @just --list --unsorted

# ---------------------------------------------------------------------------
# compose: the whole stack, PostGIS and marimohub
# ---------------------------------------------------------------------------

# Start PostGIS, apply new migrations, start marimohub
[group('compose')]
up:
    {{docker}} compose up -d --build

# Pull the latest commit and images, then restart on them
[group('compose')]
update: && up
    git pull --ff-only
    {{docker}} compose pull --ignore-buildable
    {{docker}} compose build --pull
    @new=$(grep '^MARIMOHUB_COMPUTE_IMAGE=' .env.example); \
    grep -qxF "$new" .env || echo "The notebook image changed. Set this in .env, then run just up: $new"

# Stop everything; the database and the hub's notebooks are kept
[group('compose')]
down:
    -uv run ops/marimohub/stop_notebook_sessions.py
    {{docker}} compose down

# Follow the logs of PostGIS and marimohub
[group('compose')]
logs:
    {{docker}} compose logs -f

# ---------------------------------------------------------------------------
# postgis: the database schema, migrations in db/migrations/
# ---------------------------------------------------------------------------

# Create db/migrations/<next number>_<name>.sql
[group('postgis')]
new-migration name:
    @next=$(ls db/migrations | awk -F_ '/^[0-9]+_/ { if ($1 + 0 > last) last = $1 + 0 } END { printf "%03d", last + 1 }'); \
    printf -- '-- migrate:up\n\n\n-- migrate:down\n' > "db/migrations/${next}_{{name}}.sql"; \
    echo "created db/migrations/${next}_{{name}}.sql"

# Apply new migrations to the local database, then generate-schema
[group('postgis')]
migrate: && generate-schema
    {{docker}} compose run --rm dbmate up

# Undo the latest migration in the local database
[group('postgis')]
rollback:
    {{docker}} compose run --rm dbmate rollback

# Write db/schema.sql and the diagram in docs/ from the migrations
[group('postgis')]
generate-schema:
    {{docker}} compose run --rm --entrypoint sh dbmate /db/dump_schema.sh
    uv run docs/scripts/bedrock_schema_diagram.py

# Dump the database and upload it to R2; --no-upload keeps the dump instead
[group('postgis')]
backup *args:
    {{ if os_family() == "windows" { "wsl" } else { "" } }} sh ops/backup.sh {{args}}

# ---------------------------------------------------------------------------
# marimohub: the notebooks in notebooks/
# ---------------------------------------------------------------------------

# Upload notebooks/ to marimohub, uncommitted changes included
[group('marimohub')]
push-notebooks:
    uv run ops/marimohub/push_notebooks.py
