"""Exercise the comparison workers on a frozen city without advancing simulated time."""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import partial
import json
import os
from pathlib import Path
import sys
import tempfile
from time import monotonic, sleep
import unittest
from unittest.mock import patch
import pandas as pd

from common import ROOT
sys.path.insert(0,str(ROOT/"scripts"))
import run_experiments as runner
from rental_abm.config import SCENARIOS, STANDARD_TEST_SHARES
from test_shared_landlord_profit import fixture


class FrozenSimulation:
    def __init__(self, config, city):
        self.config,self.city = config,city

    def run(self, *, source_config, output_dir):
        if source_config == "parallel":
            (output_dir/str(os.getpid())).touch()
            deadline = monotonic()+15
            while len(list(output_dir.iterdir())) < len(STANDARD_TEST_SHARES):
                if monotonic()>deadline:
                    raise TimeoutError("Five policy workers did not start together")
                sleep(.02)
        return (self.config.run.scenario,self.config.run.initial_stabilized_share,
                tuple(unit.stabilized for unit in self.city.apartments.values()),self.city.month)


def install_frozen_worker():
    runner.Simulation = FrozenSimulation


class PolicyWorkersTests(unittest.TestCase):
    def test_opt_in_profile_records_calls_inside_the_policy_worker(self):
        import pstats
        sim, _ = fixture()
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            def recorded_policy(*, source_config, output_dir):
                return output_dir
            with patch.object(runner, "Simulation") as model:
                model.return_value.run.side_effect = recorded_policy
                result, _ = runner.run_policy(sim.config, sim.city, None, "fixture", folder, profile_workers=True)
            stats = pstats.Stats(str(result / "performance.pstats"))
            self.assertTrue(any(name == "recorded_policy" for _, _, name in stats.stats))

    def test_parallel_and_serial_start_from_the_same_private_city(self):
        sim,unit=fixture()
        configs=[replace(sim.config,run=replace(sim.config.run,scenario=s)) for s in STANDARD_TEST_SHARES]
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            with patch.object(runner,"Simulation",FrozenSimulation):
                serial=dict(runner.run_policy_batch(configs,sim.city,STANDARD_TEST_SHARES,"serial",folder,1))
            pool=partial(ProcessPoolExecutor,initializer=install_frozen_worker)
            with patch.object(runner,"ProcessPoolExecutor",pool):
                parallel=dict(runner.run_policy_batch(configs,sim.city,STANDARD_TEST_SHARES,"parallel",folder,5))
            self.assertEqual(len(list(folder.iterdir())),5)
            self.assertEqual(set(serial),set(parallel))
            self.assertEqual({(scenario,share) for scenario,share,_,_ in parallel},set(STANDARD_TEST_SHARES.items()))
            self.assertTrue(unit.stabilized)

    def test_worker_thread_defaults_preserve_explicit_settings_and_restore_environment(self):
        with patch.dict(os.environ, {"OMP_NUM_THREADS": "2"}, clear=True):
            with runner.worker_thread_defaults():
                self.assertEqual(os.environ["OPENBLAS_NUM_THREADS"], "1")
                self.assertEqual(os.environ["VECLIB_MAXIMUM_THREADS"], "1")
                self.assertEqual(os.environ["OMP_NUM_THREADS"], "2")
            self.assertEqual(dict(os.environ), {"OMP_NUM_THREADS": "2"})

    def test_combined_reports_follow_requested_order_when_workers_finish_in_reverse(self):
        def reversed_batch(configs,initial,shares,source,experiment,workers, *, profile_workers=False):
            self.assertEqual(workers,3)
            for cfg in reversed(configs):
                yield experiment/f"{cfg.run.seed}-{cfg.run.scenario}",1.

        def summary(path,elapsed):
            return {"scenario":path.name.split("-",1)[1],"run_directory":path.name}

        with tempfile.TemporaryDirectory() as tmp:
            args=["run_experiments","--scenarios",*SCENARIOS,"--workers","3","--no-shared-initialization",
                  "--replications","2","--save-dir",tmp]
            with patch.object(sys,"argv",args), patch.object(runner,"run_policy_batch",reversed_batch), \
                    patch.object(runner,"comparison_row",summary), patch("rental_abm.plotting.plot_comparison"):
                runner.main()
            experiment=next(Path(tmp).glob("comparison_*"))
            manifest=json.loads((experiment/"experiment.json").read_text())
            expected=[f"{seed}-{s}" for seed in (123,124) for s in SCENARIOS]
            self.assertEqual(manifest["runs"],expected)
            self.assertEqual(pd.read_csv(experiment/"summary.csv").run_directory.tolist(),expected)
