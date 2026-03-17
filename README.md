# Loki

Loki is the shared Python adapter runtime used by Andvari and Kvasir.

It provides:

- provider prerequisite checks for `codex` and `claude`
- prompt loading and `${VAR}` substitution
- shared adapter event emission
- provider command execution
- shared test-port prompt assets

Local development:

```bash
python3 -m unittest discover -s tests
python3 -m pip install .
```
