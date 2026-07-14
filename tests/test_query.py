import importlib.util
import unittest

spec = importlib.util.spec_from_file_location("query", "skills/query/scripts/query.py")
query_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(query_module)
format_results = query_module.format_results
assert_select_only = query_module.assert_select_only
out_of_scope_datasets = query_module.out_of_scope_datasets
assert_query_in_scope = query_module.assert_query_in_scope

KITSUNE = "`moz-fx-data-shared-prod.customer_experience_derived.kitsune_retrieval_index_v1`"
ZENDESK = "`moz-fx-data-shared-prod.customer_experience_derived.zendesk_retrieval_index_v1`"


class TestFormatResults(unittest.TestCase):

    def test_empty_results_are_explicit(self):
        self.assertIn("No results", format_results([]))

    def test_rows_render_as_table(self):
        out = format_results([{"topic": "passwords", "count": 74}])
        self.assertIn("topic", out)
        self.assertIn("passwords", out)
        self.assertIn("74", out)


class TestSelectOnly(unittest.TestCase):

    def test_plain_select_ok(self):
        assert_select_only(f"SELECT a FROM {KITSUNE}")

    def test_with_cte_ok(self):
        assert_select_only(f"WITH c AS (SELECT 1 AS x) SELECT x FROM c")

    def test_keyword_inside_string_literal_ok(self):
        # 'update' inside a quoted value must not trip the guard.
        assert_select_only(f"SELECT title FROM {KITSUNE} WHERE title LIKE '%update%'")

    def test_insert_rejected(self):
        with self.assertRaises(SystemExit):
            assert_select_only("INSERT INTO t VALUES (1)")

    def test_write_keyword_anywhere_rejected(self):
        with self.assertRaises(SystemExit):
            assert_select_only(f"SELECT * FROM {KITSUNE} UNION ALL DELETE FROM u")

    def test_multiple_statements_rejected(self):
        with self.assertRaises(SystemExit):
            assert_select_only(f"SELECT 1 FROM {KITSUNE}; DROP TABLE t")


class TestOutOfScopeDatasets(unittest.TestCase):
    """out_of_scope_datasets statically scans the SQL for fully-qualified table
    references outside the allowlist. The service account's IAM is the authoritative
    boundary; this is the fast first check."""

    def test_allowed_dataset_is_in_scope(self):
        self.assertEqual(out_of_scope_datasets(f"SELECT topic FROM {KITSUNE}"), [])

    def test_two_allowed_tables_in_scope(self):
        sql = f"SELECT a.topic FROM {KITSUNE} a JOIN {ZENDESK} z USING (product)"
        self.assertEqual(out_of_scope_datasets(sql), [])

    def test_other_dataset_flagged(self):
        sql = "SELECT * FROM `moz-fx-data-shared-prod.other_dataset.secrets`"
        self.assertEqual(out_of_scope_datasets(sql), ["moz-fx-data-shared-prod.other_dataset"])

    def test_other_project_flagged(self):
        sql = f"SELECT * FROM `evil.customer_experience_derived.kitsune_retrieval_index_v1`"
        self.assertEqual(out_of_scope_datasets(sql), ["evil.customer_experience_derived"])

    def test_comma_join_smuggled_table_flagged(self):
        # A second table smuggled into `FROM a, b` is a distinct fully-qualified
        # reference and is caught even though the first table is in-scope.
        sql = f"SELECT * FROM {KITSUNE}, `secret-project.private.exfil`"
        self.assertEqual(out_of_scope_datasets(sql), ["secret-project.private"])

    def test_dotted_name_inside_string_literal_ignored(self):
        # A dotted value inside a quoted string is not a table reference.
        sql = f"SELECT title FROM {KITSUNE} WHERE title = 'evil.private.exfil'"
        self.assertEqual(out_of_scope_datasets(sql), [])

    def test_cte_and_unqualified_names_are_not_flagged(self):
        sql = f"WITH c AS (SELECT topic FROM {KITSUNE}) SELECT topic FROM c"
        self.assertEqual(out_of_scope_datasets(sql), [])

    def test_no_table_reference_is_in_scope(self):
        self.assertEqual(out_of_scope_datasets("SELECT 1 AS x"), [])

    def test_assert_raises_on_out_of_scope(self):
        with self.assertRaises(SystemExit):
            assert_query_in_scope("SELECT * FROM `other.ds.t`")

    def test_assert_passes_on_in_scope(self):
        assert_query_in_scope(f"SELECT topic FROM {KITSUNE}")  # no exception


if __name__ == "__main__":
    unittest.main()
