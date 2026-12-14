import numpy as np

from engine import remakes


def index_with(names, tails=None):
    return remakes.RemakeIndex(names=names, tails=tails or {})


def test_remake_tails_keep_the_text_after_each_remake_word():
    overview = "A Colombian remake of the U.S. TV show Breaking Bad. A re-imagining, too."
    assert remakes.remake_tails(overview) == ["of the u s tv show breaking bad a re imagining too", "too"]
    assert remakes.remake_tails("A chemistry teacher sells meth.") == []


def test_same_name_is_the_same_story():
    index = index_with(["the office", "the office", "parks and recreation"])
    assert index.same_story(0, np.array([1, 2])).tolist() == [True, False]
    short = index_with(["it", "it", "the thing"])
    assert short.same_story(0, np.array([1, 2])).tolist() == [True, False]


def test_an_overview_that_names_the_title_after_a_remake_word_is_the_same_story_both_ways():
    names = ["breaking bad", "metastasis", "better call saul"]
    index = index_with(names, {1: remakes.remake_tails("A Colombian remake of the U.S. TV show Breaking Bad.")})
    assert index.same_story(0, np.array([1, 2])).tolist() == [True, False]
    assert index.same_story(1, np.array([0, 2])).tolist() == [True, False]


def test_a_name_far_after_the_remake_word_or_too_short_does_not_count():
    far = "A remake of an old film. " + "x " * 60 + "Breaking Bad fans will like it."
    index = index_with(["breaking bad", "it", "other"], {2: remakes.remake_tails(far + " A remake of It.")})
    assert index.same_story(2, np.array([0, 1])).tolist() == [False, False]
