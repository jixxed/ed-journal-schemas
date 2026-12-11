.DEFAULT_GOAL := build
SCHEMA_NAMES := $(filter-out common,$(notdir $(patsubst %/,%,$(dir $(wildcard schemas/*/*.json))))) # all */*.json files under schemas, excluding common/common.json

PAGE_FRAGMENTS := $(addprefix includes/gen/page_fragments/,$(addsuffix .md,$(SCHEMA_NAMES)))
CARD_FRAGMENTS := $(addprefix includes/gen/card_fragments/,$(addsuffix .fragment.md,$(SCHEMA_NAMES)))
DOCS_PAGES := $(addprefix docs/,$(addsuffix .md,$(SCHEMA_NAMES)))

# This is used by generate's dependencies and ungenerate
DOC_PAGE_CONTENT = printf '%s\n' '# $(1)' '' '--8<-- "gen/page_fragments/$(1).md"'

.PHONY: help install generate ungenerate verify dev ci spellcheck install-hooks uninstall-hooks

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install: ## Sync Python dependencies via uv
	uv sync
build: ## Builds the static site with Zensical WITHOUT GENERATING files
	uv run zensical build
generate: $(PAGE_FRAGMENTS) $(CARD_FRAGMENTS) $(DOCS_PAGES) ## Generates markdown stubs and markdown fragments for every event type
	cat includes/gen/card_fragments/*.fragment.md > includes/gen/card_fragments/_cards.md

ungenerate: ## Detects any markdown files that are identical to the generated stubs and removes them (use this to commit only useful files). Does not touch includes/gen
	@set -e; \
	$(foreach schema,$(SCHEMA_NAMES), \
		if [ -f "docs/$(schema).md" ] && \
			$(call DOC_PAGE_CONTENT,$(schema)) | cmp -s - "docs/$(schema).md"; then \
			rm -- "docs/$(schema).md"; \
			echo "Removed docs/$(schema).md"; \
		fi; \
	)
verify: ## Asserts all markdown files have the relevant stub import

dev: install generate ## Generate all the stubs, then start a local dev-server
	uv run zensical serve
ci: install generate ## Target invoked by CI.

spellcheck: ## Run spellchecking with typos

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


# -- autogen files below

define SCHEMA_RULES
includes/gen/page_fragments/$(1).md: schemas/$(1)/$(1).json
	@mkdir -p $$(@D)
	@echo "<!-- GENERATED FILE. DO NOT MODIFY BY HAND -->" > $$@
	uv run scripts/gen_page_fragment.py $$< >> $$@

includes/gen/card_fragments/$(1).fragment.md: schemas/$(1)/$(1).json
	@mkdir -p $$(@D)
	uv run scripts/gen_card_fragment.py $$< > $$@

docs/$(1).md: schemas/$(1)/$(1).json
	@if [ ! -e "$$@" ]; then \
		$(call DOC_PAGE_CONTENT,$(1)) > "$$@"; \
		echo "Generated $$@"; \
	else \
		echo "Skipping $$@ (already exists)"; \
	fi
endef

$(foreach schema,$(SCHEMA_NAMES),$(eval $(call SCHEMA_RULES,$(schema))))