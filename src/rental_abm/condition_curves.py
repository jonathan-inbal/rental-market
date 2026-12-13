"""Double-precision fits of condition-specific lease probabilities from a frozen market."""
from collections import defaultdict

import numpy as np

from .listing_outcomes import LocalMatchRates, decreasing_rates, posterior_match_rates
from .vacancy_beliefs import vacancy_probability

try:
    from ._pricing_accel import pool_rows
except ImportError:
    pool_rows = None


class Trials:
    """One owner's visible rounds, in their original order, including any private evidence."""
    def __init__(self, rounds):
        prices = np.array([r.rent for r in rounds], dtype=float)
        self.log_prices = np.log(np.maximum(.01, prices))
        self.quality = np.array([r.quality for r in rounds], dtype=float)
        self.caps = np.array([r.rent if r.cap_bound else np.inf for r in rounds], dtype=float)
        self.matches = np.array([r.matched for r in rounds], dtype=float)
        self.distinct_prices = np.unique(prices)


class CurveRequest:
    def __init__(self, prior, trials, quality, asks, floor, ceiling, factors):
        self.prior, self.trials, self.quality = prior, trials, quality
        observed = trials.distinct_prices
        interior = observed[(floor < observed) & (observed < ceiling)]
        scheduled = np.maximum(floor, np.multiply.outer(asks, factors)).ravel()
        self.prices = np.unique(np.maximum(.01, np.concatenate((scheduled, [floor], interior))))
        self.ask_indices = np.searchsorted(self.prices, np.maximum(.01, asks))

    def result(self, knots, rates, counts):
        prior = self.prior
        model = LocalMatchRates(tuple(knots.tolist()), tuple(rates.tolist()), prior.reserved_share, prior.anchor,
                                prior.vacancy_gap, prior.weights[1])
        return model, float(np.max(counts[self.ask_indices]))

    def fit(self, pricing):
        t, p = self.trials, self.prior
        knots, rates, counts = _posterior(self.prices, t.log_prices, t.quality, self.quality,
            t.caps, t.matches, p.anchor, p.vacancy_gap, p.weights, pricing)
        _pool(rates, counts + pricing.outcome_prior_rounds)
        return self.result(knots, rates, counts)


def _posterior(prices, observed, grades, target, caps, matches, anchor, gap, prior_weights, pricing):
    knots = np.log(prices)
    base = np.clip(vacancy_probability(np.exp(knots), anchor, gap, prior_weights), 1e-8, 1-1e-8)
    rates, counts = posterior_match_rates(prices, knots, observed, grades, target, matches, caps, base,
        pricing.outcome_price_width, pricing.outcome_quality_width, pricing.outcome_prior_rounds)
    return knots, rates, counts


def _pool(rates, weights):
    width = rates.shape[-1]
    rows, masses = rates.reshape(-1, width), weights.reshape(-1, width)
    if pool_rows is not None:
        pool_rows(rows, masses)
    else:
        for row, mass in zip(rows, masses, strict=True):
            row[:] = decreasing_rates(row, mass)


def _fit_block(jobs, pricing):
    if len(jobs) == 1:
        return [jobs[0].fit(pricing)]
    samples = [j.trials for j in jobs]
    priors = [j.prior for j in jobs]
    knots, rates, counts = _posterior(
        np.stack([j.prices for j in jobs]), np.stack([s.log_prices for s in samples]),
        np.stack([s.quality for s in samples]), np.array([j.quality for j in jobs])[:, None],
        np.stack([s.caps for s in samples]), np.stack([s.matches for s in samples]),
        np.array([p.anchor for p in priors])[:, None], np.array([p.vacancy_gap for p in priors])[:, None],
        np.array([p.weights for p in priors]).T[:, :, None], pricing)
    _pool(rates, counts + pricing.outcome_prior_rounds)
    return [j.result(x, y, n) for j, x, y, n in zip(jobs, knots, rates, counts, strict=True)]


class CurveBatch:
    """Price independent projects before any of the candidate investments are funded."""
    def __init__(self, pricing):
        self.pricing = pricing
        self.groups = defaultdict(list)
        self.pending = {}
        self.forecasts = []

    def queue(self, fits, key, request, finish):
        # Cache identity denotes the exact owner-visible sample and protection class.
        identity = id(fits), key
        if identity not in self.pending:
            job = request()
            self.pending[identity] = fits, key, job
            self.groups[len(job.trials.matches), len(job.prices)].append(identity)
        self.forecasts.append((fits, key, finish))

    def finish(self):
        # Bound temporary weight matrices. No padding, rounding, or mixed-owner reductions.
        for (trials, knots), ids in self.groups.items():
            limit = max(1, 65536 // (trials*knots))
            for start in range(0, len(ids), limit):
                block = [self.pending[i] for i in ids[start:start+limit]]
                results = _fit_block([job for _, _, job in block], self.pricing)
                for (fits, key, _), fit in zip(block, results, strict=True):
                    fits[key] = fit
        for fits, key, finish in self.forecasts:
            finish(*fits[key])
        self.groups.clear()
        self.pending.clear()
        self.forecasts.clear()
