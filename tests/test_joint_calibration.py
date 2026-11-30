import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd
from common import Simulation  # Set up the shared source tree.
from rental_abm.forecast_diagnostics import forecast_diagnostics, sparse_sample_probabilities
from rental_abm.joint_calibration import TARGETS, SCALES, baseline_moments, joint_loss, welfare_row, window_rows


class JointCalibrationTests(unittest.TestCase):
    def test_sparse_evidence_counts_and_forecast_timing(self):
        self.assertEqual(sparse_sample_probabilities(0,0,0), (1.,1.))
        self.assertEqual(sparse_sample_probabilities(4,2,2), (1/6,1.))
        with TemporaryDirectory() as temp:
            path = Path(temp)
            config = dict(run=dict(seed=1),pricing=dict(lookback_months=6,comparable_quality_band=1))
            (path/"config_resolved.json").write_text(json.dumps(config))
            units = {key:dict(id=key,owner_id="owner") for key in ("A","B","C","D")}
            state = dict(apartments=units,neighborhoods={"north":{},"south":{}},
                         landlords={"owner":dict(information_score=1.)})
            (path/"initial_state.json").write_text(json.dumps(state))
            data = [(2,"A",50.,True),(3,"A",100.,True),(4,"B",150.,False),
                    (6,"C",200.,True),(7,"D",1000.,True)]
            pd.DataFrame([dict(month=m,apartment_id=a,rent=r,quality=5.,neighborhood_id="north",market_priced=mp)
                          for m,a,r,mp in data]).to_csv(path/"new_leases.csv",index=False)
            event = dict(event="listing_priced",month=7,apartment_id="D",market_estimate=155.)
            (path/"events.jsonl").write_text(json.dumps(event)+"\n")
            area, signings = forecast_diagnostics(path,7,7)
            self.assertEqual(area.comparable_move_ins.tolist(), [2,0])
            self.assertEqual(area.probability_zero_visible.tolist(), [0.,1.])
            self.assertEqual(signings.iloc[0].signed_estimate,150.)
            self.assertEqual(signings.iloc[0].posted_estimate,155.)

    def test_owner_margin_uses_ratio_of_sums_and_welfare_units_are_distinct(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            data = pd.DataFrame(dict(month=[11,12,13],gross_rental_income=[2.,10.,90.],
                                     operating_costs=[10.,10.,40.], fixed_upkeep=[0.,8.,30.],
                                     turnover_costs=[0.,2.,0.], social_surplus=[100.,20.,100.],
                                     consumer_surplus=[100.,10.,10.],producer_surplus=[0.,10.,90.],
                                     landlord_cash_profit=[0.,-2.,50.],resident_months=[1,1,2],buyout_payments=[0,0,0]))
            data.to_csv(path/"monthly_surplus.csv",index=False)
            targets = {key:[v,v] for key,v in TARGETS.items() if key!="owner_operating_margin"}
            pd.DataFrame(dict(month=[12,13],**targets)).to_csv(path/"nyc_calibration.csv",index=False)
            moments = baseline_moments(path,12,13)
            self.assertEqual(moments["owner_operating_margin"],.5)
            self.assertAlmostEqual(joint_loss(moments,SCALES), ((.5-TARGETS["owner_operating_margin"])/.10)**2/4)
            pd.DataFrame(dict(month=[11,12,13,13],state=["on_market","on_market","withdrawn","renovating"],
                              reserve_value=[10.,5.,30.,7.])).to_csv(path/"apartments.csv",index=False)
            matched = pd.DataFrame(dict(month=[12,13],common_price_consumer_surplus=[1.,2.],
                                        common_price_social_surplus=[11.,92.],realized_bundle_income_gain=[2.,3.],
                                        unvalued_households=[2,4]))
            row = welfare_row(path,matched,12,13,0.)
            self.assertEqual(row["resource_adjusted_social_surplus"], 120.-38.-2.-12.)
            self.assertEqual(row["opening_cohort_income_gain"],5.)
            self.assertEqual(row["opening_cohort_unvalued_months"],6)
            with self.assertRaises(ValueError):
                window_rows(matched,11,13)
