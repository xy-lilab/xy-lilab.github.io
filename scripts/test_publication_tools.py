"""Offline checks for manual bibliography helpers."""

import io
import unittest
from unittest.mock import patch

import query_pubs


class ManualToolTests(unittest.TestCase):
    def test_nonconsecutive_equal_contribution_is_not_cofirst(self):
        record = """@article{example,
  first_author={Hong Peng},
  corresponding_author={Xiaozhen Peng},
  lab_authors={Yiya Zhang; Xiaozhen Peng; Other Member},
  equal_contributors={Hong Peng; Zhaoxia Zou; Yiya Zhang; Xiaozhen Peng},
  role_verified={PMC10470811},
}
"""
        with patch.object(query_pubs.BIB.__class__, "read_text", return_value=record):
            item, = query_pubs.parse()
            self.assertEqual(item["first"], ["Hong Peng"])
            self.assertIn("Yiya Zhang", item["equal"])
            self.assertEqual(item["pending"], ["Other Member"])
            self.assertEqual(item["ordinary"], [])
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                query_pubs.author_query("Xiaozhen Peng", show_list=True)
                self.assertEqual(out.getvalue().count("通讯/同等贡献"), 1)
        with patch.object(query_pubs.BIB.__class__, "read_text", return_value=record.replace("PMC10470811", "")):
            item, = query_pubs.parse()
            self.assertEqual(item["equal"], [])
            self.assertIn("Yiya Zhang", item["pending"])

    def test_role_lookup_uses_whole_names(self):
        self.assertTrue(query_pubs.match("Guo Li", ["GUO-LI"]))
        self.assertFalse(query_pubs.match("Guo Li", ["Guoliang Yang", "Xingguo Liu"]))
        self.assertFalse(query_pubs.match("Yiya Zhang", ["Han"]))
        self.assertFalse(query_pubs.match("", ["Ji Li"]))
        self.assertFalse(query_pubs.match("李吉", ["Ji Li"]))
