import os
import unittest
from unittest.mock import patch

import numpy as np

from rental_abm import _metal_welfare, income_inversion as inversion


class WelfareAccelerationTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(290)
        n = 257
        def field(lo, hi):
            return rng.uniform(lo, hi, n)
        self.terms = (
            field(1, 2), field(0, .7), field(-2, 2), field(0, .15),
            field(2000, 8000), field(.4, 1.5), field(0, 2),
            field(0, 400), field(300, 7000),
            field(1, 10), field(2, 5), field(.2, 2), field(.2, 3),
            field(.6, 1.5), field(0, .3), field(1, 3),
        )
        self.spending = np.geomspace(.001, 70000., n)
        self.high = np.maximum(1., self.spending * field(.01, 8.))
        self.goal = inversion._utility(self.terms, self.spending)

    def cpu_answer(self):
        with patch.object(inversion, "spending_hint", return_value=None):
            return inversion.spending_for_utility(self.terms, self.goal, self.high)

    def test_rounded_gpu_hints_preserve_every_households_result(self):
        expected = self.cpu_answer()
        hint = self.spending.astype(np.float32)
        with patch.object(inversion, "spending_hint", return_value=hint):
            observed = inversion.spending_for_utility(self.terms, self.goal, self.high)
        np.testing.assert_array_equal(observed, expected)

    def test_bad_hints_and_nonmonotone_rows_fall_back_individually(self):
        weight = self.terms[len(inversion.BUDGET_FIELDS) + inversion.QUALITY_FIELDS.index("quality_weight")]
        weight[::5] = 15.  # The quality term exceeds the derivative bound.
        self.goal = inversion._utility(self.terms, self.spending)
        hint = self.spending.copy()
        hint[1::5], hint[2::5], hint[3::5] = np.nan, -1., 12.
        self.high[4::5] = self.spending[4::5]  # Target exactly at old upper bound.
        expected = self.cpu_answer()
        with patch.object(inversion, "spending_hint", return_value=hint):
            observed = inversion.spending_for_utility(self.terms, self.goal, self.high)
        np.testing.assert_array_equal(observed, expected)

    def test_rows_crossing_memory_batch_boundary_keep_their_own_brackets(self):
        expected = self.cpu_answer()
        with patch.object(inversion, "_ROWS_PER_BATCH", 51):
            np.testing.assert_array_equal(self.cpu_answer(), expected)

    def test_small_disabled_and_legacy_requests_do_not_initialize_metal(self):
        with patch.object(_metal_welfare, "_pipeline", side_effect=AssertionError):
            self.assertIsNone(_metal_welfare.spending_hint(self.terms, self.high, self.goal))
            with patch.dict(os.environ, {"RENTAL_ABM_METAL": "off"}):
                self.assertIsNone(_metal_welfare.spending_hint((), np.zeros(40000), None))
        legacy = self.terms[:9]
        with patch.object(inversion, "spending_hint", side_effect=AssertionError):
            result = inversion.spending_for_utility(legacy, inversion._utility(legacy, self.spending), self.high)
        np.testing.assert_allclose(result, self.spending, rtol=1e-13)

    def test_actual_metal_output_matches_cpu(self):
        terms = tuple(np.tile(x, 130) for x in self.terms)
        high, goal = np.tile(self.high, 130), np.tile(self.goal, 130)
        if _metal_welfare.spending_hint(terms, high, goal) is None:
            self.skipTest("A Metal device and the optional Python bridge are required")
        with patch.object(inversion, "spending_hint", return_value=None):
            expected = inversion.spending_for_utility(terms, goal, high)
        np.testing.assert_array_equal(inversion.spending_for_utility(terms, goal, high), expected)

    def test_unavailable_driver_selects_the_cpu_path(self):
        with (patch.object(_metal_welfare.sys, "platform", "darwin"),
              patch.object(_metal_welfare.platform, "machine", return_value="arm64"),
              patch.dict(os.environ, {"RENTAL_ABM_METAL": "auto"}),
              patch.object(_metal_welfare, "_pipeline", side_effect=RuntimeError("no device"))):
            self.assertIsNone(_metal_welfare.spending_hint((), np.zeros(40000), None))
