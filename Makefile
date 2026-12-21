OPENGREP_VERSION := 2.2.0
OPENGREP_SHA256 := c5c4eaa125fb86348107e90faedee4fb8dfcd69b02eede3d035a7dd798e73a74
GITLEAKS_VERSION := 8.30.1
GITLEAKS_SHA256 := 551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
TOOLS := $(CURDIR)/.tools
export PATH := $(TOOLS):$(PATH)

.PHONY: check lint types test audit secrets workflows tools mutation dogfood

check: lint types test audit secrets workflows

lint:
	uv run ruff format --check
	uv run ruff check

types:
	uv run basedpyright

test:
	uv run coverage run -m pytest
	uv run coverage report

audit:
	mkdir -p $(TOOLS)
	uv export --quiet --frozen --no-emit-project --format requirements-txt --output-file $(TOOLS)/audit.txt
	uvx pip-audit@2.10.1 --strict --require-hashes --disable-pip -r $(TOOLS)/audit.txt

secrets: $(TOOLS)/gitleaks
	gitleaks git --no-banner --redact .

workflows:
	uvx zizmor@1.33.1 --offline .github/workflows

tools: $(TOOLS)/opengrep $(TOOLS)/gitleaks

$(TOOLS)/opengrep:
	mkdir -p $(TOOLS)
	curl -fsSL -o $@.tmp https://github.com/opengrep/opengrep/releases/download/v$(OPENGREP_VERSION)/opengrep_linux_x86
	echo "$(OPENGREP_SHA256)  $@.tmp" | sha256sum -c -
	chmod +x $@.tmp && mv $@.tmp $@

$(TOOLS)/gitleaks:
	mkdir -p $(TOOLS)
	curl -fsSL -o $(TOOLS)/gitleaks.tar.gz https://github.com/gitleaks/gitleaks/releases/download/v$(GITLEAKS_VERSION)/gitleaks_$(GITLEAKS_VERSION)_linux_x64.tar.gz
	echo "$(GITLEAKS_SHA256)  $(TOOLS)/gitleaks.tar.gz" | sha256sum -c -
	tar -xzf $(TOOLS)/gitleaks.tar.gz -C $(TOOLS) gitleaks
	rm $(TOOLS)/gitleaks.tar.gz

mutation:
	uv run mutmut run
	uv run mutmut export-cicd-stats
	uv run python scripts/check_mutation_score.py mutants/mutmut-cicd-stats.json 85

dogfood: $(TOOLS)/opengrep
	opengrep test .codejury/rules
	uv run codejury scan $(if $(LLM_GEMINI_KEY),,--triage none) $(if $(BASE),--diff $(BASE),)
