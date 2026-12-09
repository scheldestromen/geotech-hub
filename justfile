# Docker runs inside WSL on Windows, natively elsewhere.
docker := if os_family() == "windows" { "wsl docker" } else { "docker" }

# Keeps Git Bash on Windows from turning container paths such as /db/… into Windows paths.
export MSYS_NO_PATHCONV := "1"

# List the recipes by group, in the order you use them
[private]
default:
    @just --list --unsorted

# ---------------------------------------------------------------------------
# The stack: PostGIS and marimohub
# ---------------------------------------------------------------------------

# Start PostGIS, apply new migrations, start marimohub
[group('stack')]
up:
    {{docker}} compose up -d --build

# Stop everything; the database and the hub's notebooks are kept
[group('stack')]
down:
    -uv run ops/hub.py end-sessions
    {{docker}} compose down

# Follow the logs of PostGIS and marimohub
[group('stack')]
logs:
    {{docker}} compose logs -f

# ---------------------------------------------------------------------------
# The database schema: migrations in db/migrations/
# ---------------------------------------------------------------------------

# Create db/migrations/<next number>_<name>.sql
[group('database')]
new-migration name:
    @next=$(ls db/migrations | awk -F_ '/^[0-9]+_/ { if ($1 + 0 > last) last = $1 + 0 } END { printf "%03d", last + 1 }'); \
    printf -- '-- migrate:up\n\n\n-- migrate:down\n' > "db/migrations/${next}_{{name}}.sql"; \
    echo "created db/migrations/${next}_{{name}}.sql"

# Apply new migrations to the local database, then generate-schema
[group('database')]
migrate: && generate-schema
    {{docker}} compose run --rm dbmate up

# Undo the latest migration in the local database
[group('database')]
rollback:
    {{docker}} compose run --rm dbmate rollback

# Write db/schema.sql and the diagram in docs/ from the migrations
[group('database')]
generate-schema:
    {{docker}} compose run --rm --entrypoint sh dbmate /db/dump_schema.sh
    uv run docs/scripts/bedrock_schema_diagram.py

# ---------------------------------------------------------------------------
# Notebooks
# ---------------------------------------------------------------------------

# Upload notebooks/ to marimohub, uncommitted changes included
[group('notebooks')]
push-notebooks:
    uv run ops/hub.py sync
