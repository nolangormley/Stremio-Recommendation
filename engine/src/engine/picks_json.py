"""The picks file that the addon reads (`engine catalog`, `.cache/engine-picks.json`)."""

import json
from collections.abc import Mapping
from pathlib import Path

from engine.graph import Graph
from engine.recommend import Catalog, Recommendation, blend_profiles, explore_sample, recommend
from engine.seed_rows import seed_rows

GENRE_OPTIONS = json.loads((Path(__file__).parent / "genre_options.json").read_text())


def catalogs(
    graph: Graph,
    catalog: Catalog,
    profiles: dict[str, dict[str, dict]],
    count: int = 50,
    exclude: frozenset[str] = frozenset(),
    implicit: dict[str, float] | None = None,
    holdout_ids_by_profile: Mapping[str, frozenset[str]] | None = None,
) -> dict:
    """JSON-ready picks for each profile and, with two or more profiles, for the household.

    Each profile gets `byGenre` with the three Picks rows filtered to each
    canonical genre. Each profile also gets `because`: per kind, a short row
    for each of its favorite titles (see `seed_rows`).
    """
    index_of = {title_id: index for index, title_id in enumerate(graph.title_ids)}

    def card(index: int) -> dict:
        return {
            "id": str(graph.title_ids[index]),
            "kind": str(catalog.kinds[index]),
            "name": str(catalog.names[index]),
            "year": int(catalog.years[index]) or None,
            "vibes": catalog.vibes[index],
            "keywords": catalog.keywords[index],
        }

    def pick(item: Recommendation) -> dict:
        index = index_of[item.title_id]
        return {
            "id": item.title_id,
            "name": str(catalog.names[index]),
            "year": int(catalog.years[index]) or None,
            "score": round(item.score, 4),
            "because": [str(catalog.names[index_of[seed]]) for seed in item.because],
            "link": item.link,
            "becauseWanted": item.because_wanted,
            "vibes": catalog.vibes[index],
            "keywords": catalog.keywords[index],
        }

    def describe(results: dict[str, list[Recommendation]]) -> dict[str, list[dict]]:
        return {row: [pick(item) for item in items] for row, items in results.items()}

    def genre_rows(members: list[str], blend) -> dict[str, dict[str, list[dict]]]:
        return {
            genre: describe(recommend(graph, catalog, profiles, members, count, exclude, implicit, blend, genre=genre))
            for genre in GENRE_OPTIONS
        }

    def profile_output(name: str) -> dict:
        blend = blend_profiles(
            graph, catalog, profiles, [name], exclude, implicit, holdout_ids_by_profile=holdout_ids_by_profile
        )
        member_holdout = (holdout_ids_by_profile or {}).get(name)
        return {
            **describe(recommend(
                graph, catalog, profiles, [name], count, exclude, implicit, blend,
                holdout_ids_by_profile=holdout_ids_by_profile,
            )),
            "byGenre": genre_rows([name], blend),
            "explore": [card(index) for index in explore_sample(graph, catalog, name, profiles[name])],
            "because": {
                kind: [{"seed": card(seed), "picks": [pick(item) for item in items]} for seed, items in rows]
                for kind, rows in seed_rows(
                    graph, catalog, profiles[name], blend, holdout_ids=member_holdout
                ).items()
            },
        }

    output: dict = {"profiles": {name: profile_output(name) for name in profiles}}
    # The keyword matches of every pool title, also titles that are not picks: the /rate deck shows their warnings.
    output["keywords"] = {
        str(title_id): keywords for title_id, keywords in zip(graph.title_ids, catalog.keywords, strict=True) if keywords
    }
    if len(profiles) > 1:
        members = list(profiles)
        blend = blend_profiles(
            graph, catalog, profiles, members, exclude, implicit, holdout_ids_by_profile=holdout_ids_by_profile
        )
        output["household"] = {
            **describe(recommend(
                graph, catalog, profiles, members, count, exclude, implicit, blend,
                holdout_ids_by_profile=holdout_ids_by_profile,
            )),
            "byGenre": genre_rows(members, blend),
        }
    return output
