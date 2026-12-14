import unittest
import numpy as np

from bcqe.tissueseg import (
    validate_tissue_ontology, validate_expert_tissue_mask,
    multiclass_mask_agreement, nnunet_eligibility_gate,
)


ONTOLOGY={
    "ontology_id":"TISSUE-RESEARCH-001",
    "version":"0.1.0",
    "approved_by_role":"BREAST_RADIOLOGIST",
    "classes":[
        {"label_id":1,"name":"class_alpha","definition":"Expert-defined tissue class alpha."},
        {"label_id":2,"name":"class_beta","definition":"Expert-defined tissue class beta."},
    ],
}


class TissueSegTests(unittest.TestCase):
    def test_ontology_requires_expert_approval_and_unique_ids(self):
        good=validate_tissue_ontology(ONTOLOGY)
        self.assertEqual(good["ontology_id"],ONTOLOGY["ontology_id"])
        bad={**ONTOLOGY,"approved_by_role":"DATA_SCIENTIST"}
        with self.assertRaises(ValueError):
            validate_tissue_ontology(bad)
        duplicated={**ONTOLOGY,"classes":[ONTOLOGY["classes"][0],ONTOLOGY["classes"][0]]}
        with self.assertRaises(ValueError):
            validate_tissue_ontology(duplicated)

    def test_expert_mask_alignment_and_class_ids(self):
        mask=np.zeros((32,32),dtype=np.uint8)
        mask[4:14,4:14]=1
        mask[15:24,15:24]=2
        record=validate_expert_tissue_mask(
            mask,(32,32),ONTOLOGY,"ADJUDICATED_TISSUE_MASK","reader-pseudo-1",
            "annotation-protocol-v1","ADJUDICATED",
            image_key="a"*64,image_sha256="b"*64,subject_key="p1",laterality="L",view_position="CC"
        )
        self.assertTrue(record["pixel_annotation_only"])
        self.assertEqual(record["pixel_counts_by_label_id"]["1"],100)
        with self.assertRaises(ValueError):
            validate_expert_tissue_mask(mask,(33,32),ONTOLOGY,"EXPERT_TISSUE_MASK","reader-x","p1","NOT_ADJUDICATED",image_key="a"*64,image_sha256="b"*64,subject_key="p1",laterality="L",view_position="CC")
        with self.assertRaises(ValueError):
            validate_expert_tissue_mask(mask.astype(float),(32,32),ONTOLOGY,"EXPERT_TISSUE_MASK","reader-x","p1","ADJUDICATED",image_key="a"*64,image_sha256="b"*64,subject_key="p1",laterality="L",view_position="CC")

    def test_annotation_is_bound_to_source_image_identity_and_view(self):
        mask=np.zeros((16,16),dtype=np.uint8)
        mask[2:8,2:8]=1
        record=validate_expert_tissue_mask(
            mask,(16,16),ONTOLOGY,"EXPERT_TISSUE_MASK","reader-pseudo-2","proto-2","ADJUDICATED",
            image_key="c"*64,image_sha256="d"*64,subject_key="p2",laterality="R",view_position="MLO"
        )
        self.assertEqual(record["image_key"],"c"*64)
        self.assertEqual(record["image_sha256"],"d"*64)
        self.assertEqual(record["laterality"],"R")
        self.assertEqual(record["view_position"],"MLO")
        with self.assertRaises(ValueError):
            validate_expert_tissue_mask(
                mask,(16,16),ONTOLOGY,"EXPERT_TISSUE_MASK","reader-pseudo-2","proto-2","ADJUDICATED",
                image_key="not-a-hash",image_sha256="d"*64,subject_key="p2",laterality="R",view_position="MLO"
            )

    def test_density_labels_and_finding_boxes_are_not_tissue_masks(self):
        mask=np.ones((20,20),dtype=np.uint8)
        for source in ["BI_RADS_DENSITY_LABEL","FINDING_BOUNDING_BOX","MODEL_PREDICTION"]:
            with self.assertRaises(ValueError):
                validate_expert_tissue_mask(mask,(20,20),ONTOLOGY,source,"reader-x","p1","ADJUDICATED",image_key="a"*64,image_sha256="b"*64,subject_key="p1",laterality="L",view_position="CC")

    def test_interreader_agreement_is_per_class(self):
        a=np.zeros((16,16),dtype=np.uint8); a[2:8,2:8]=1
        b=a.copy(); b[8:12,8:12]=2
        result=multiclass_mask_agreement(a,b,ONTOLOGY)
        self.assertEqual(result["per_class"]["1"]["dice"],1.0)
        self.assertEqual(result["per_class"]["2"]["dice"],0.0)

    def test_nnunet_is_blocked_without_expert_masks(self):
        gate=nnunet_eligibility_gate([],ONTOLOGY,[],None)
        self.assertFalse(gate["eligible_for_nnunet_training"])
        self.assertIn("NO_EXPERT_TISSUE_MASKS",gate["blocking_reasons"])

    def test_nnunet_eligibility_requires_consistent_ontology_and_split(self):
        mask=np.zeros((20,20),dtype=np.uint8); mask[2:10,2:10]=1; mask[10:18,10:18]=2
        records=[]
        for reader, shift in [("p1",0),("p2",1),("p3",2)]:
            shifted=np.roll(mask,shift=shift,axis=0)
            records.append(validate_expert_tissue_mask(
                shifted,(20,20),ONTOLOGY,"ADJUDICATED_TISSUE_MASK",
                f"reader-{reader}","proto-1","ADJUDICATED",
                image_key=f"{(10+shift):064x}",image_sha256=f"{(20+shift):064x}",
                subject_key=reader,laterality="L",view_position="CC"
            ))
        gate=nnunet_eligibility_gate(
            records,ONTOLOGY,["p1","p2","p3"],
            {"train":["p1"],"validation":["p2"],"test":["p3"]}
        )
        self.assertTrue(gate["eligible_for_nnunet_training"])
        leakage=nnunet_eligibility_gate(
            records,ONTOLOGY,["p1","p2","p3"],
            {"train":["p1"],"validation":["p1","p2"],"test":["p3"]}
        )
        self.assertFalse(leakage["eligible_for_nnunet_training"])
        self.assertIn("PATIENT_SPLIT_LEAKAGE",leakage["blocking_reasons"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
