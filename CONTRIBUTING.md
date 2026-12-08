# Contributing

Thanks for helping. This is a small plugin: hooks (Python, standard library only), shell and PowerShell helpers, and
skills (Markdown). Changes are welcome as pull requests.

## Setup

- Python 3.12 or 3.13 (the README says 3.12 or newer; CI runs both), `bash` (Git Bash on Windows), `git`; Windows, Linux or macOS.
- Test dependency: `python -m pip install pytest`. The hooks themselves use only the standard library; do not add a
  runtime dependency without opening an issue first.

## Run the checks

```
python -m pytest -q tests
python scripts/smoke_hooks.py
bash scripts/lockq_test.sh
```

- `pytest` must be green; `smoke_hooks.py` must report 0 mismatches.
- `lockq_test.sh` exercises the heavy-run queue; set `LQ_PYTHON` to your Python if `python` is not on `PATH`.
- Tests must be hermetic: no real home directory, no network, no secrets. Use `tmp_path` and neutral values (`example.com`,
  `10.0.0.5`, `my-project`).

## Style

- Hooks fail open: an error inside a hook must never block the user; add a test for the failure path.
- Most hooks have an on/off switch `hooks.<name>` in `hooks/impl/config.py` (the README lists the hooks without one); a new switch key needs a default there and a line in
  `templates/orchestra.json.example` and `README.md`.
- Texts are English. A phrase that is searched for in foreign text (a prompt, a reply) may also list a Russian form;
  keep such strings as contracts and cover both forms in `tests/test_bilingual_contracts.py`.
- Plain ASCII punctuation in code, comments and docs (no long dashes, no curly quotes).
- Keep changes small and focused; do not reformat code you are not changing.
- Do not commit machine-specific values: host names, IP addresses, user names, local paths.

## Pull requests

1. Fork, create a branch from `main`.
2. Make the change with a test; update `README.md` and `CHANGELOG.md` when behavior changes.
3. Run the checks above.
4. Open a pull request and fill in the template. Describe what changed and why, and how you checked it.

## Reporting problems

Bugs and ideas: open an issue with the templates. Security problems: see `SECURITY.md`; do not open a public issue.
