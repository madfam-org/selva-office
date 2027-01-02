#!/usr/bin/env bash
# Stop before reading configuration or credentials. Older servers can accept a
# campaign before an operator receives the response. Staging is retired.
printf '%s\n' 'BLOCKED: campaign loop requires owner review. No operation attempted.' >&2
printf '%s\n' 'See docs/campaign-handoff-verification.md for isolated image checks only.' >&2
exit 2
