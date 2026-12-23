COMPOSE = docker compose -f infra/docker/docker-compose.yml

.PHONY: up services models down logs db-shell test

# Run everything in Docker: http://localhost:3000
up:
	$(COMPOSE) up -d --build

# Run only PostgreSQL, Redis and Ollama, to develop the API and frontend outside Docker
services:
	$(COMPOSE) up -d postgres redis ollama

# Download the local models into the Ollama container
models:
	$(COMPOSE) exec ollama ollama pull llama3.1:8b
	$(COMPOSE) exec ollama ollama pull nomic-embed-text

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f

db-shell:
	$(COMPOSE) exec postgres psql -U postgres -d leasebuddy

# What CI runs. Uses a database of its own, next to the one from `make services`.
test:
	-$(COMPOSE) exec postgres createdb -U postgres leasebuddy_test
	cd backend && poetry run ruff check . ../lambdas && poetry run mypy . && \
		DATABASE_URL=postgresql://postgres:postgres@localhost:5432/leasebuddy_test REDIS_URL= poetry run pytest
	cd frontend && bun run lint && bun x next typegen && bun x tsc --noEmit
