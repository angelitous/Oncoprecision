import unittest
import numpy as np

from bcqe.density import (
    OrdinalLogisticRegression, encode_density_labels, quadratic_weighted_kappa,
    density_classification_metrics, pairwise_reader_concordance,
    aggregate_breast_views, validate_density_group_splits,
)


class DensityTests(unittest.TestCase):
    def test_strict_label_crosswalk(self):
        np.testing.assert_array_equal(encode_density_labels(["D1","D2","D3","D4"]), [1,2,3,4])
        with self.assertRaises(ValueError):
            encode_density_labels(["A","B","C","D"])

    def test_ordinal_model_returns_valid_probabilities(self):
        rng=np.random.default_rng(21)
        x=[]; y=[]
        for label, center in enumerate([-1.8,-0.6,0.6,1.8], start=1):
            x.extend((center+rng.normal(0,.55,30)).tolist())
            y.extend([label]*30)
        X=np.asarray(x).reshape(-1,1)
        labels=np.asarray(y)
        model=OrdinalLogisticRegression(max_iter=1200).fit(X,labels,feature_names=["nvce_intensity_mean"])
        probs=model.predict_proba(X)
        self.assertEqual(probs.shape,(len(y),4))
        self.assertTrue(np.isfinite(probs).all())
        self.assertTrue(np.all(probs>=0))
        np.testing.assert_allclose(probs.sum(axis=1),1.0,atol=1e-8)
        pred=model.predict(X)
        metrics=density_classification_metrics(labels,pred)
        self.assertGreater(metrics["quadratic_weighted_kappa"],0.65)
        self.assertEqual(metrics["unit_of_analysis"],"BREAST")
        manifest=model.to_manifest()
        self.assertEqual(manifest["target_labels"],["D1","D2","D3","D4"])
        self.assertEqual(manifest["task_id"],"TC04-DENS-001")
        self.assertEqual(manifest["unit_of_analysis"],"BREAST")

    def test_feature_label_leakage_rejected(self):
        X=np.arange(16,dtype=float).reshape(-1,1)
        y=["D1"]*4+["D2"]*4+["D3"]*4+["D4"]*4
        with self.assertRaises(ValueError):
            OrdinalLogisticRegression().fit(X,y,feature_names=["birads_density_label"])

    def test_bilateral_views_are_aggregated_at_breast_level(self):
        X=np.array([[1.,2.],[1.2,2.2],[2.,3.],[2.2,3.2]])
        out=aggregate_breast_views(
            X,["f1","f2"],["p1","p1","p2","p2"],["L","L","R","R"],
            ["CC","MLO","CC","MLO"],["D2","D2","D3","D3"]
        )
        self.assertEqual(out["unit_of_analysis"],"BREAST")
        self.assertEqual(out["feature_matrix"].shape,(2,2))
        np.testing.assert_allclose(out["feature_matrix"],[[1.1,2.1],[2.1,3.1]])
        self.assertEqual(out["labels"].tolist(),[2,3])

    def test_cross_view_label_conflict_requires_adjudication(self):
        with self.assertRaisesRegex(ValueError,"disagreement"):
            aggregate_breast_views(
                np.array([[1.],[1.1]]),["f1"],["p1","p1"],["L","L"],["CC","MLO"],["D2","D3"]
            )

    def test_reader_concordance_is_reported_separately(self):
        reader_labels=np.array([["D1","D1"],["D2","D2"],["D3","D2"],["D4","D4"]])
        out=pairwise_reader_concordance(reader_labels)
        self.assertTrue(out["reference_property_not_model_performance"])
        self.assertEqual(out["n_readers"],2)
        self.assertGreater(out["mean_pairwise_quadratic_weighted_kappa"],0)

    def test_patient_group_splits_reject_overlap(self):
        with self.assertRaises(ValueError):
            validate_density_group_splits(["p1","p2"],["p2"],["p3"])
        self.assertTrue(validate_density_group_splits(["p1"],["p2"],["p3"])["disjoint"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
