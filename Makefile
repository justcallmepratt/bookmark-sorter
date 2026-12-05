# One command for CI and people: `make verify`.
PYTHON ?= python3
SCRIPTS := skill/bookmark-organizer/scripts

.PHONY: help verify test

help: ## List targets
	@grep -E '^[a-z]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

verify: test ## Everything CI runs

test: ## Unit tests (standard library only)
	$(PYTHON) -m unittest discover -s $(SCRIPTS) -p "test_*.py" -v
