"""Pruning the versions a deploy leaves behind: every version below the live one that no alias serves goes, except, in prod, the one just below live."""

from __future__ import annotations

from apx_aws.lambda_.abc import Alias


def protected(aliases: list[dict]) -> set[str]:
    return {str(a["version"]) for a in aliases} | {
        str(v) for a in aliases for v in a["weights"]
    }


def stale(published: list[str], aliases: list[dict], keep_previous: bool) -> list[str]:
    kept = protected(aliases)
    served = [int(v) for v in kept if v.isdigit()]

    if not served:
        return []

    live = max(served)
    below = [v for v in published if v.isdigit() and int(v) < live]

    if keep_previous and below:
        kept.add(below[-1])

    return [v for v in below if v not in kept]


def prune(alias: Alias, keep_previous: bool) -> list[str]:
    aliases = alias.aliases()

    if not aliases:
        return []

    removed: list[str] = []

    for version in stale(alias.versions(), aliases, keep_previous):
        if version in protected(alias.aliases()):
            continue

        alias.delete_version(version)
        removed.append(version)

    return removed
