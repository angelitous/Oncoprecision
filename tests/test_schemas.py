import unittest

from jsonschema import Draft202012Validator

from bcqe.schema_validation import (
    ContractValidationError,
    get_validator,
    registered_schemas,
    validate_contract,
)


class ContractSchemaTests(unittest.TestCase):
    def test_all_registered_schemas_compile_as_draft_2020_12(self):
        schemas = registered_schemas()
        self.assertEqual(len(schemas), 5)
        for schema_name in schemas:
            validator = get_validator(schema_name)
            self.assertIsInstance(validator, Draft202012Validator)

    def test_result_contract_rejects_incomplete_or_unknown_fields(self):
        with self.assertRaises(ContractValidationError):
            validate_contract(
                {"contract_id": "OP-TC04", "unexpected": True},
                "tissue-characterization-result.schema.json",
            )

    def test_schema_registry_rejects_unregistered_paths(self):
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            get_validator("../../external-schema.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
