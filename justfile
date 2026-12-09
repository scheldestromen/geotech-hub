# Docker runs inside WSL on Windows, natively elsewhere.
docker := if os_family() == "windows" { "wsl docker" } else { "docker" }

# Keeps Git Bash on Windows from turning container paths such as /db/… into Windows paths.
export MSYS_NO_PATHCONV := "1"

# List the recipes
default:
    @just --list

# Start PostGIS, apply new migrations, start marimohub
up:
    {{docker}} compose up -d --build

# Stop them and their notebook kernels; the database and the hub's notebooks stay in Docker volumes
down:
    -uv run ops/hub.py end-sessions
    {{docker}} compose down

# Start a migration in db/migrations/, named <timestamp>_<name>.sql
new-migration name:
    {{docker}} compose run --rm dbmate new {{name}}

# Apply new migrations to the database, then regenerate db/schema.sql
migrate: && schema
    {{docker}} compose run --rm dbmate up

# Undo the latest migration in the database
rollback:
    {{docker}} compose run --rm dbmate rollback

# Regenerate db/schema.sql from db/migrations/, and the schema diagram in docs/ from it
schema:
    {{docker}} compose run --rm --entrypoint sh dbmate /db/dump_schema.sh
    uv run docs/scripts/bedrock_schema_diagram.py

# Push notebooks/ into marimohub, uncommitted changes included
sync:
    uv run ops/hub.py sync

# Follow the logs of PostGIS and marimohub
logs:
    {{docker}} compose logs -f
