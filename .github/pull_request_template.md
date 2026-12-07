## What
<!-- Short description of the change -->

## Module / owner

## How tested
- [ ] `docker compose --profile test run --rm --build tests` is green
- [ ] New migration (if schema changed)
- [ ] Swagger docs look right

## Reviewer checklist
- [ ] Status changes go through `scooter_state.transition()` with a row lock
- [ ] Retryable POSTs use `Idempotency-Key`
- [ ] Input validation + RBAC on new endpoints
