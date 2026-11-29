.PHONY: up up-d down restart ps seed test logs logs-worker shell-api shell-worker shell-web migrate

## Start all services (builds images if needed)
up:
	docker compose up --build

## Start in detached mode
up-d:
	docker compose up --build -d

## Stop all services and remove containers
down:
	docker compose down

## Restart services without rebuilding
restart:
	docker compose up -d

## Show container status
ps:
	docker compose ps

## Seed the demo tenant, admin user, and supplier
seed:
	docker compose run --rm api uv run python -m app.scripts.seed

## Run pytest against catalogue_test on the host
## Requires: Postgres, Redis, MinIO to be running (make up-d first)
test:
	cd api && uv run pytest -v

## Tail logs
logs:
	docker compose logs -f

## Tail worker logs
logs-worker:
	docker compose logs -f worker

## Open a shell in the API container
shell-api:
	docker compose exec api bash

## Open a shell in the worker container
shell-worker:
	docker compose exec worker bash

## Open a shell in the web container
shell-web:
	docker compose exec web sh

## Apply Alembic migrations inside the api container
migrate:
	docker compose exec api uv run alembic upgrade head
