import unittest

from conductor_orca import schema


class SchemaContractTest(unittest.TestCase):
    def test_every_contract_requires_schema_version_one(self):
        for name in schema.SCHEMAS:
            contract = schema.load_schema(name)
            self.assertIn("schema_version", contract.get("required", []), name)
            self.assertEqual(contract["properties"]["schema_version"]["const"], 1, name)

    def test_task_and_report_contracts_validate_realistic_records(self):
        spec = {
            "schema_version": 1, "task": "add gate", "profile": "personal", "repo": "toolkit",
            "role": "implement", "budget": {"max_cost_usd": 2, "max_time": "30m"},
            "files_in_scope": ["bin/gate"],
            "criteria": [{"id": "C1", "text": "gate passes", "level": "unit", "test": "python -m unittest"}],
            "context_pack": "none", "rules": ["test first"],
        }
        report = {
            "schema_version": 1, "result": "done",
            "criteria": [{"id": "C1", "status": "met",
                          "red": {"cmd": "test", "exit": 1}, "green": {"cmd": "test", "exit": 0}}],
            "files_changed": ["bin/gate"], "tests_added": 1, "tests_removed": 0,
            "risks": [], "nano_brain_queries": 1,
        }
        self.assertEqual(schema.validate(spec, "task-spec"), [])
        self.assertEqual(schema.validate(report, "worker-report"), [])


if __name__ == "__main__":
    unittest.main()
