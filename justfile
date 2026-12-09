# Docker runs inside WSL on Windows, natively elsewhere.
docker := if os_family() == "windows" { "wsl docker" } else { "docker" }

# List the recipes
default:
    @just --list

# Start PostGIS and marimohub
up:
    {{docker}} compose up -d --build

# Stop them and their notebook kernels; the database and the hub's notebooks stay in Docker volumes
down:
    -uv run ops/hub.py end-sessions
    {{docker}} compose down

# Push notebooks/ into marimohub, uncommitted changes included
sync:
    uv run ops/hub.py sync

# Follow the logs of PostGIS and marimohub
logs:
    {{docker}} compose logs -f
