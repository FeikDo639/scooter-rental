# Git workflow

The course audits commit distribution and PR reviews automatically, so:

1. **Never push to `main` directly.** Branch off `main`:
   `git checkout main && git pull && git checkout -b feature/rides-start-end`
2. Small commits with clear messages (`feat(rides): end ride with price calculation`).
   Commit from **your own** GitHub account — commits are counted per author.
3. Open a Pull Request → at least **one teammate reviews** and leaves real comments → then merge.
4. Before opening a PR run: `docker compose --profile test run --rm --build tests` (all green).
5. New tables → new Alembic migration (`docker compose run --rm migrate alembic revision -m "add rides"`),
   never edit `0001_core_schema.py`.
6. Change scooter status **only** through `app/services/scooter_state.transition()`.
7. Every mutating POST that a client may retry must go through `run_idempotent()` (see `app/api/reservations.py`).

Branch names: `feature/<module>-<thing>`, `fix/<thing>`, `docs/<thing>`, `test/<thing>`.
