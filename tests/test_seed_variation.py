from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from rental_abm.seed_comparison import housing_window, save_seed_variation


class SeedVariationTests(unittest.TestCase):
    def test_housing_window_counts_only_posted_vacancies(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            pd.DataFrame(dict(month=[241, 242, 243], occupied_count=[2, 0, 0],
                              vacancy_rate=[.8, 1., 1.])).to_csv(root / "monthly.csv", index=False)
            # The unit history records asking rent only for units available to a tenant.
            pd.DataFrame([(241, None), (241, None), (241, 900.), (241, None),
                          (242, None), (243, 1000.)], columns=["month", "asking_rent"]).to_csv(
                              root / "apartments.csv", index=False)
            raw = housing_window(root, 241, 243, ["vacancy_rate"])
            self.assertAlmostEqual(raw.available_rental_vacancy.iloc[0], 1 / 3)
            self.assertTrue(pd.isna(raw.available_rental_vacancy.iloc[1]))
            self.assertEqual(raw.available_rental_vacancy.iloc[2], 1.)
            raw[["month", "available_rental_vacancy"]].to_csv(root / "nyc_calibration.csv", index=False)
            pd.testing.assert_frame_equal(raw, housing_window(root, 241, 243, ["vacancy_rate"]))

    def test_equal_weight_sample_deviation_within_each_policy(self):
        seeds = [20, 40, 60]
        policies = ["free_market", "buyout_reset"]
        rows = pd.DataFrame([
            dict(seed=seed, immigration_rate=.07, scenario=policy,
                 final_occupancy=.75, final_mean_quality=4.,
                 final_mean_occupied_rent=seed * scale, social_surplus=0.)
            for policy, scale in zip(policies, [1., 10.]) for seed in seeds])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_seed_variation(rows.iloc[::-1], seeds, [.07], policies, root)
            result = pd.read_csv(root / "seed_variation.csv").set_index("scenario")
            self.assertTrue(result.seed_count.eq(3).all())
            self.assertEqual(result.loc["buyout_reset", "final_mean_occupied_rent_mean"], 400.)
            self.assertEqual(result.loc["free_market", "final_mean_occupied_rent_sample_sd"], 20.)
            self.assertTrue(result.final_mean_occupied_rent_cv_pct.eq(50.).all())
            self.assertTrue(result.final_occupancy_pct_cv_pct.eq(0.).all())
            self.assertTrue(result.social_surplus_cv_pct.isna().all())
            self.assertTrue((root / "seed_variation.png").is_file())
            for incomplete in (rows.iloc[1:], pd.concat([rows, rows.iloc[:1]])):
                with self.assertRaises(ValueError):
                    save_seed_variation(incomplete, seeds, [.07], policies, root)
