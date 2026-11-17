"""The seeds named in the "because" line of a pick.

A want-list title is a positive seed, but the profile has not seen it, so
"Because you liked <title>" is false for it. The line names seeds of one
sort only: the sort of the strongest seed. When that seed is a want-list
title, the explanation is marked, so the text can say "Because you want to
watch <title>"; otherwise the want-list seeds are left out.
"""

from dataclasses import dataclass

from engine.graph import Graph

EXPLAIN = 3


@dataclass(frozen=True)
class Explanation:
    seeds: list[str]  # Title ids, strongest first.
    wanted: bool = False  # True when the seeds are want-list titles.


def explain(
    graph: Graph, reasons: dict[int, list[tuple[float, int]]], candidate: int, wanted: frozenset[int] = frozenset()
) -> Explanation:
    """The seeds that contribute most to `candidate`. `wanted` holds the want-list seeds, as title indices."""
    ranked = list(dict.fromkeys(seed for _, seed in sorted(reasons.get(candidate, []), reverse=True)))
    lead_wanted = bool(ranked) and ranked[0] in wanted
    named = [seed for seed in ranked if (seed in wanted) == lead_wanted]
    return Explanation(seeds=[str(graph.title_ids[seed]) for seed in named[:EXPLAIN]], wanted=lead_wanted)
