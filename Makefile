PYTHON ?= python3

.PHONY: lint lint-selftest links links-selftest check

lint:
	$(PYTHON) scripts/lint.py

lint-selftest:
	$(PYTHON) scripts/lint.py --selftest

links:
	$(PYTHON) bin/check_links.py --dist tests/fixture/dist --redirects tests/fixture/redirects.json --warn-only

links-selftest:
	$(PYTHON) bin/check_links.py --selftest

check: lint lint-selftest links-selftest
