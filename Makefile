.DEFAULT_GOAL := help

.PHONY: help clean clean_pycache lint format test inspect

PY_FILES = molu/ plugins/ tests/ examples/ serve.py

help:
	@echo ""
	@echo "clean                         : Remove cache files and directories"
	@echo "lint                          : Check code style and types"
	@echo "format                        : Auto-format and fix code"
	@echo "test                          : Run all tests"
	@echo ""

clean:
	@echo "Removing cache..."
	@find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	@find . -type d -name .pytest_cache -exec rm -rf {} + 2>/dev/null || true
	@find . -type d -name .ruff_cache -exec rm -rf {} + 2>/dev/null || true
	@find . -type d -name .mypy_cache -exec rm -rf {} + 2>/dev/null || true
	@find . -type d -name "*.egg-info" -exec rm -rf {} + 2>/dev/null || true
	@find . -type f -name "*.pyc" -delete 2>/dev/null || true
	@find . -type f -name "*.pyo" -delete 2>/dev/null || true
	@find . -type f -name ".coverage" -delete 2>/dev/null || true
	@echo "Done."

clean_pycache:
	@find . | grep -E "(__pycache__|\.pyc|\.pyo$$)" | xargs rm -rf

lint:
	@uv run ruff format $(PY_FILES) --diff
	@uv run ruff check $(PY_FILES)
	@uv run mypy molu/

format:
	@uv run ruff format $(PY_FILES)
	@uv run ruff check --fix $(PY_FILES)

# pytest.ini_options.addopts = "-ra -v --no-header"
# pytest.ini_options.testpaths = ["tests/"]
test:
	@uv run pytest -m "not slow" --disable-socket --allow-unix-socket
	@uv run pytest -m "slow" --disable-socket --allow-unix-socket

inspect:
	@uv run python serve.py --allow shell --allow read=. --allow write=. --allow network & npx @modelcontextprotocol/inspector