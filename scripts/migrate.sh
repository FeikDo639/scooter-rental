#!/bin/sh
# One-shot job run by the `migrate` compose service before API replicas start.
set -e
alembic upgrade head
python -m scripts.seed
