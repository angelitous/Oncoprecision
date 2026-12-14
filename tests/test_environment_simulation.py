import unittest
from bcqe.environment import dependency_simulation


class DependencySimulationTests(unittest.TestCase):
    def test_conflict_and_baseline_are_reproduced(self):
        result = dependency_simulation()
        self.assertTrue(result["all_simulations_match"])
        scenarios = result["scenarios"]
        self.assertEqual(scenarios["observed_conflict_after_gradio_6_5_1_install"]["actual_result"], "FAIL")
        self.assertEqual(scenarios["colab_2026_10_controlled_baseline"]["actual_result"], "PASS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
