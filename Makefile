.DEFAULT_GOAL := build

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Sync Python dependencies via uv
	uv sync
build: ## Builds the static site with Zensical WITHOUT GENERATING files
	uv run zensical build
generate: ## Generates markdown stubs and markdown fragments for every event type

ungenerate: ## Detects any markdown files that are identical to the generated stubs and removes them (use this to commit only useful files)

verify: ## Asserts all markdown files have the relevant stub import

dev: ## Generate all the stubs, then start a local dev-server

ci: install generate ## Target invoked by CI.

spellcheck: ## Run spellchecking with typos

.PHONY: install-hooks uninstall-hooks

install-git-hook: ## Optional, run once to install a pre-commit hook that will run the pre-commit make target
	@mkdir -p "$$(git rev-parse --git-path hooks)"
	@printf '%s\n' \
		'#!/usr/bin/env bash' \
		'set -e' \
		'make pre-commit' \
		> "$$(git rev-parse --git-path hooks)/pre-commit"
	@chmod +x "$$(git rev-parse --git-path hooks)/pre-commit"
	@echo "Installed pre-commit hook"
pre-commit: ungenerate verify spellcheck ## Optional, runs ungenerate, spellcheck and verify, to be invoked before commit
	@echo "todo"
uninstall-git-hook: ## Optional, gets rid of the hook installed via install-git-hook
	@HOOK="$$(git rev-parse --git-path hooks)/pre-commit"; \
	if [ -f "$$HOOK" ]; then \
		rm "$$HOOK"; \
		echo "Removed pre-commit hook"; \
	else \
		echo "No pre-commit hook installed"; \
	fi