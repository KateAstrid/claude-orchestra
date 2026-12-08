## What changed and why

## How it was checked

- [ ] `python -m pytest -q tests`
- [ ] `python scripts/smoke_hooks.py` (0 mismatches)
- [ ] `bash scripts/lockq_test.sh` (if the queue scripts changed)

## Checklist

- [ ] A test covers the change (including the failure path of a hook)
- [ ] `README.md` and `CHANGELOG.md` are updated when behavior changes
- [ ] No private values (host names, IP addresses, user names, local paths, secrets)
