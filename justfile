# OSINTToys task runner
# Install just: https://github.com/casey/just#installation

# List available recipes
default:
    @just --list

# Ensure backend/factories/apikeys.json exists (prevents Docker creating a directory)
init-apikeys:
    @cp -n backend/factories/apikeys_default.json backend/factories/apikeys.json 2>/dev/null || true

# Build Docker images
build: init-apikeys
    docker compose build

# Start all services (Docker)
up: init-apikeys
    docker compose up -d backend frontend redis tor

# Stop all services
down:
    docker compose down

# Follow logs for a service (default: backend)
logs service="backend":
    docker compose logs -f {{ service }}

# Show running containers
ps:
    docker compose ps

# Open a shell in the backend container
shell-backend:
    docker compose exec backend bash

# Run backend tests inside the container
test *args:
    docker compose exec backend pytest -v {{ args }}

# Restart a service
restart service:
    docker compose restart {{ service }}

# Full rebuild: stop, build, start
rebuild: init-apikeys
    docker compose down
    docker compose build
    docker compose up -d backend frontend redis tor

# Remove containers, volumes, and locally-built images
clean:
    docker compose down -v --rmi local

# Import a browser-exported cookie file into the persistent cookie volume
# AND mirror it into apikeys.json so the frontend reflects it.
# Usage: just cookies-import linkedin ~/linkedin_export.json
cookies-import module file:
    @test -f "{{ file }}" || { echo "source file not found: {{ file }}" >&2; exit 1; }
    @mkdir -p backend/cookies
    .venv/bin/python install/scripts/grab_cookies.py \
        --module {{ module }} --import-file "{{ file }}" \
        --out "backend/cookies/{{ module }}_cookies.json"

# Grab cookies from local browsers into the persistent cookie volume.
# Tries all browsers unless one is named. Close the target browser first
# (a running browser locks its cookie database).
# Usage: just cookies-grab linkedin linkedin.com [firefox]
cookies-grab module domain browser="":
    #!/usr/bin/env sh
    set -e
    extra=""
    [ -n "{{ browser }}" ] && extra="--browser {{ browser }}"
    .venv/bin/python install/scripts/grab_cookies.py \
        --module {{ module }} --domain {{ domain }} \
        --out "backend/cookies/{{ module }}_cookies.json" $extra

# Run without Docker: API + worker + web UI on http://127.0.0.1:4300
serve:
    ./osinttoys serve
