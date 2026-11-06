"""The "because" link: a short phrase that says how a seed and a pick are linked."""

import re

from engine.graph import CORATING_WEIGHT, SHARED_SHRINKAGE, TMDB_RECS_WEIGHT, Graph

# How `link_phrase()` names a shared feature, by feature type. Genres are too broad to name.
# The role comes first ("director X"), as a series credits many episode directors.
LINK_PHRASES = {
    "director": "director {}",
    "writer": "writer {}",
    "actor": "also stars {}",
    "self": "also with {}",
    "composer": "composer {}",
    "cinematographer": "cinematographer {}",
    "editor": "editor {}",
    "production_designer": "production designer {}",
    "producer": "producer {}",
    "keyword": "also about {}",
    "network": "also on {}",
}
CORATING_PHRASE = "liked by its fans"
TMDB_RECS_PHRASE = "often recommended together"
# A shared person who created only one of the two series. The phrase follows the
# seed title ("Because you liked <seed> (<phrase>)").
SEED_CREATOR_PHRASE = "creator {}"
CANDIDATE_CREATOR_PHRASE = "{}, who created this show"
NON_PERSON_TYPES = frozenset({"keyword", "network"})
# The most people that a shared-creator phrase names.
MAX_CREATORS_NAMED = 2
# A named link replaces an opaque one (co-ratings, TMDB recs) when it is at least
# this share of the opaque link's strength. Checked on 2026-11-05 by eye: at 1/3
# the named links read right ("true crime", "hidden camera", "also stars
# Matthew McConaughey"); below that they are often incidental.
NAMED_LINK_SHARE = 1 / 3
# Feature types that can replace an opaque link. Writers and minor crew are left
# out, and directors of series: on a series they are mostly staff or episode
# directors, not the reason two shows feel alike.
PREFERRED_TYPES = frozenset({"director", "actor", "self", "keyword", "network"})
PREFERRED_SERIES_TYPES = PREFERRED_TYPES - {"director"}
# TMDB keywords that do not make sense after "also about": the TMDB tone tags
# (the vibes show tone), production facts, and very broad source tags.
UNNAMED_KEYWORDS = frozenset({
    "absurd", "admiring", "adoring", "affectation", "aggressive", "ambiguous", "amused", "angry", "antagonistic",
    "anxious", "appreciative", "approving", "arrogant", "assertive", "audacious", "authoritarian", "awestruck",
    "baffled", "bold", "callous", "campy", "cautionary", "celebratory", "cerebral", "cheerful", "cliché",
    "comforting", "compassionate", "complex", "critical", "curious", "deadpan", "defiant", "depressing",
    "disgusted", "distressing", "dramatic", "dubious", "empathetic", "enchant", "energetic", "enraged", "euphoric",
    "excited", "exhilarated", "exuberant", "factual", "familiar", "frantic", "frightened", "gloomy", "grim",
    "harsh", "hilarious", "hopeful", "hopeless", "horrified", "incredulous", "informative", "inspirational",
    "instructive", "intense", "introspective", "joyful", "lighthearted", "melancholy", "meta", "mischievous",
    "nostalgic", "ominous", "playful", "powerful", "pretentious", "provocative", "psychological", "questioning",
    "rebellious", "reflective", "reminiscent", "romantic", "sarcastic", "scathing", "shocking", "sentimental",
    "sincere", "sinister", "skeptical", "somber", "straightforward", "suspense", "suspenseful", "sympathetic",
    "tense", "thoughtful", "tragic", "vibrant", "vindictive", "whimsical", "wistful", "witty", "zealous",
    "woman director", "duringcreditsstinger", "aftercreditsstinger", "black and white", "3d animation",
    "independent film", "sequel", "remake", "spin off", "miniseries", "interview", "flashback",
    "based on novel or book", "based on true story", "based on movie", "based on tv series",
    "offbeat", "pov (point of view)",
    # Keywords that repeat a genre.
    "action", "adventure", "anime", "biography", "comedy", "crime", "documentary", "drama", "family", "fantasy",
    "history", "horror", "musical", "mystery", "romance", "science fiction", "sitcom", "sports", "thriller", "war",
    "western",
})
DECADE_KEYWORD = re.compile(r"\d{2,4}s")


def _nameable(feature_type: str, label: str) -> bool:
    if feature_type not in LINK_PHRASES:
        return False
    return feature_type != "keyword" or not (label in UNNAMED_KEYWORDS or DECADE_KEYWORD.fullmatch(label))


def link_phrase(graph: Graph, seed: int, candidate: int) -> str | None:
    """A short phrase for the strongest single link between two titles, or None.

    Two series with a shared creator always get "creator <name>": a staff
    writer can be the strongest feature, but the creator explains the link.
    Otherwise the parts compared are each nameable shared feature (shrunk as
    in `blended_similarity`), the weighted co-rating similarity, and the
    weighted TMDB recommendation link. The largest part gives the phrase,
    but a preferred named feature at `NAMED_LINK_SHARE` of an opaque link or
    more wins over it, since it says more to the viewer. A shared person who
    created one of the two series is named as its creator, in any role, and
    is preferred.
    """
    seed_creators, candidate_creators = graph.creators.get(seed, {}), graph.creators.get(candidate, {})
    shared = sorted(seed_creators[person_id] for person_id in seed_creators.keys() & candidate_creators.keys())
    if shared:
        names = shared[:MAX_CREATORS_NAMED]
        return f"creator{'s' if len(names) > 1 else ''} {' and '.join(names)}"
    contributions = graph.matrix_weighted[seed].multiply(graph.matrix[candidate]).tocoo()
    shrink = contributions.nnz / (contributions.nnz + SHARED_SHRINKAGE)
    preferred_types = PREFERRED_SERIES_TYPES if graph.is_series[candidate] else PREFERRED_TYPES
    named_value, named_phrase, preferred_value, preferred_phrase = 0.0, None, 0.0, None
    for column, value in zip(contributions.col, contributions.data):
        feature_id = str(graph.feature_ids[column])
        feature_type = feature_id.split(":", 1)[0]
        label = graph.feature_labels.get(feature_id, feature_id).removeprefix("#")
        if not _nameable(feature_type, label):
            continue
        phrase, preferred = LINK_PHRASES[feature_type].format(label), feature_type in preferred_types
        if feature_type not in NON_PERSON_TYPES:
            person_id = feature_id.split(":", 1)[1]
            if person_id in seed_creators:
                phrase, preferred = SEED_CREATOR_PHRASE.format(label), True
            elif person_id in candidate_creators:
                phrase, preferred = CANDIDATE_CREATOR_PHRASE.format(label), True
        if value * shrink > named_value:
            named_value, named_phrase = value * shrink, phrase
        if preferred and value * shrink > preferred_value:
            preferred_value, preferred_phrase = value * shrink, phrase
    opaque_value, opaque_phrase = 0.0, None
    if graph.has_corating[seed] and graph.has_corating[candidate]:
        opaque_value, opaque_phrase = CORATING_WEIGHT * graph.corating_scale * graph.corating[seed, candidate], CORATING_PHRASE
    if TMDB_RECS_WEIGHT * graph.tmdb_recs[seed, candidate] > opaque_value:
        opaque_value, opaque_phrase = TMDB_RECS_WEIGHT * graph.tmdb_recs[seed, candidate], TMDB_RECS_PHRASE
    if named_value >= opaque_value:
        return named_phrase
    if preferred_phrase and preferred_value >= NAMED_LINK_SHARE * opaque_value:
        return preferred_phrase
    return opaque_phrase
