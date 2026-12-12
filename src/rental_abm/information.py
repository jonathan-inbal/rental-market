"""Independent, reproducible information scores and finite market samples."""

import hashlib
import math
from dataclasses import replace
import numpy as np


def information_rng(seed, *keys):
    digest = hashlib.sha256(repr((seed, *keys)).encode()).digest()
    return np.random.default_rng(int.from_bytes(digest[:16], "big"))


def uniform_score(rng, lower, upper):
    return float(rng.uniform(lower, upper))


SCORE_RULES = {"uniform": uniform_score}


def fixed_information_scores(economy, *, tenant=None, landlord=None):
    """Apply an experimental information score to each specified role."""
    changes = {}
    for role, score in (("tenant", tenant), ("landlord", landlord)):
        if score is not None:
            changes[f"{role}_information_rule"] = "uniform"
            changes[f"{role}_information_min"] = score
            changes[f"{role}_information_max"] = score
    return replace(economy, **changes) if changes else economy


def initialize_score(agent, role, economy, seed):
    rule = getattr(economy, f"{role}_information_rule")
    if agent.information_score is not None:
        if not 0 <= agent.information_score <= 1:
            raise ValueError(f"Invalid information score for {role} {agent.id}")
        return
    if rule == "legacy":
        return
    lower = getattr(economy, f"{role}_information_min")
    upper = getattr(economy, f"{role}_information_max")
    agent.information_score = SCORE_RULES[rule](information_rng(seed, role, agent.id), lower, upper)


def sample_size(population, fraction):
    """Round to the nearest whole unit, with half units rounded up."""
    return min(population, math.floor(population * fraction + 0.5))
