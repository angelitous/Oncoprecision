import unittest
import numpy as np
from bcqe.nvce_mlle import (
    mine_hard_negatives, triplet_margin_loss, fit_temperature, apply_temperature,
    threshold_at_target_sensitivity, binary_calibration_metrics,
    measure_lesion_components, lesion_mask_metrics, extract_numeric_feature_vector,
    build_adjudicated_vector_bank, validate_group_disjointness,
)

class NVCEMLLETests(unittest.TestCase):
    def test_hard_negative_mining_returns_nearest_confirmed_negatives(self):
        anchors=np.array([[1,0],[0,1]],dtype=float)
        negatives=np.array([[.99,.01],[0.8,.2],[-1,0]],dtype=float)
        result=mine_hard_negatives(anchors,negatives,top_k=2)
        self.assertEqual(result[0]['negative_indices'][0],0)
        self.assertEqual(len(result),2)

    def test_triplet_loss_prefers_separated_negative(self):
        a=np.array([[1.,0.]])
        p=np.array([[.99,.01]])
        n=np.array([[-1.,0.]])
        self.assertAlmostEqual(triplet_margin_loss(a,p,n),0.0,places=5)

    def test_temperature_fit_and_probability_calibration(self):
        logits=np.array([-3,-2,-1,-.5,.5,1,2,3]*3,dtype=float)
        labels=np.array([0,0,0,0,1,1,1,1]*3)
        fitted=fit_temperature(logits,labels)
        probs=apply_temperature(logits,fitted['temperature'])
        self.assertTrue(np.all((probs>=0)&(probs<=1)))
        self.assertGreater(fitted['temperature'],0)

    def test_threshold_uses_target_sensitivity(self):
        p=np.array([.1,.2,.3,.6,.7,.8,.9,.95])
        y=np.array([0,0,0,0,1,1,1,1])
        r=threshold_at_target_sensitivity(p,y,.75)
        self.assertGreaterEqual(r['sensitivity_calibration'],.75)

    def test_calibration_metrics(self):
        r=binary_calibration_metrics([.1,.9],[0,1])
        self.assertAlmostEqual(r['brier'],.01,places=6)
        self.assertAlmostEqual(r['ece'],.1,places=6)

    def test_measurement_with_anisotropic_spacing_and_resize(self):
        m=np.zeros((20,30),bool); m[5:10,7:17]=True
        r=measure_lesion_components(m,[0.1,0.2],scale_y=2,scale_x=3,pixel_spacing_validated=True)
        self.assertEqual(len(r),1)
        self.assertEqual(r[0]['area_px'],50)
        self.assertAlmostEqual(r[0]['area_mm2'],6.0,places=6)
        self.assertAlmostEqual(r[0]['width_mm'],6.0,places=6)
        self.assertAlmostEqual(r[0]['height_mm'],1.0,places=6)
        self.assertEqual(r[0]['calibration_status'],'PIXEL_SPACING_PROJECTED')
        self.assertEqual(r[0]['measurement_scope'],'2D_PROJECTED_NOT_TRUE_3D_TUMOR_SIZE')

    def test_missing_spacing_falls_back_to_pixels(self):
        m=np.zeros((10,10),bool); m[2:5,2:5]=True
        r=measure_lesion_components(m,[0.1,0.2],pixel_spacing_validated=False)
        self.assertIsNone(r[0]['area_mm2'])
        self.assertEqual(r[0]['calibration_status'],'PIXELS_ONLY_NO_VALIDATED_SPACING')
        self.assertFalse(r[0]['physical_units_valid'])

    def test_numeric_feature_vector_is_stable_and_excludes_labels(self):
        x=np.zeros((32,32),np.float32); roi=np.zeros((32,32),bool); roi[3:29,3:29]=True
        fat=np.zeros_like(roi); fat[roi]=True
        fg=np.zeros_like(roi); fat[10:20,10:20]=False; fg[10:20,10:20]=True
        unc=roi & ~(fat|fg)
        out=extract_numeric_feature_vector(x,roi,fat,fg,unc)
        self.assertEqual(len(out['feature_names']),len(out['feature_vector']))
        self.assertIn('high_intensity_cluster_fraction_grid_r1_c1',out['features'])
        self.assertNotIn('birads',out['features'])

    def test_vector_bank_accepts_only_adjudicated_negative_samples(self):
        x=np.array([[1.,0.],[0.,1.],[-1.,0.]])
        bank=build_adjudicated_vector_bank(x,[0,0,1],['a','b','c'],['ADJUDICATED','UNREVIEWED','ADJUDICATED'])
        self.assertEqual(bank['sample_ids'],['a'])
        self.assertEqual(bank['n'],1)

    def test_group_split_leakage_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_group_disjointness(['p1','p2'],['p3'],['p2'])
        self.assertTrue(validate_group_disjointness(['p1'],['p2'],['p3'])['disjoint'])

    def test_mask_metrics(self):
        a=np.zeros((8,8),bool); a[2:5,2:5]=True
        self.assertEqual(lesion_mask_metrics(a,a)['dice'],1.0)

if __name__=='__main__': unittest.main(verbosity=2)
