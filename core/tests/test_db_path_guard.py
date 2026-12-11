"""A flag passed where a database path was expected must not create a database file."""
import os
import tempfile
import unittest

from goldintel.db.repository import SQLiteRepository


class DbPathGuardTest(unittest.TestCase):
    def test_new_database_named_like_an_option_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "--help")
            with self.assertRaises(ValueError):
                SQLiteRepository(path)
            self.assertFalse(os.path.exists(path))

    def test_ordinary_new_database_still_opens(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "goldintel.db")
            repo = SQLiteRepository(path)
            try:
                self.assertTrue(os.path.exists(path))
            finally:
                repo.conn.close()

    def test_in_memory_database_still_opens(self):
        repo = SQLiteRepository(":memory:")
        repo.conn.close()


if __name__ == "__main__":
    unittest.main()
