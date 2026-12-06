"""Stable Today ranker IDs shared by configuration and slate assembly."""
from typing import Literal, get_args

TodayRanker = Literal["goal_cos_v1", "goal_lib_v1", "composite_v1", "interleave_v1"]
# Composite is the fallback branch in slate assembly and needs no comparison constant.
GOAL_COS, GOAL_LIB, _, INTERLEAVE = get_args(TodayRanker)
