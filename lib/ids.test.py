#!/usr/bin/env python3
# Tests for lib/ids.py. Run: python3 lib/ids.test.py
#
# What matters: a work item's id is epoch seconds, the creating session's
# eight hex, then four random hex; no session, no id; the shape never changes.
import datetime
import re
import sys
import unittest
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ids  # noqa: E402

NOW = 1790836842
SID = "67be3625-1111-4222-8333-444455556666"
SHAPE = re.compile(r"^[0-9]{10}[0-9a-f]{12}$")


class IdsTest(unittest.TestCase):
    def test_shape_is_seconds_session_then_four_hex(self):
        i = ids.new_item_id(NOW, SID)
        self.assertRegex(i, SHAPE)
        self.assertEqual((i[:10], i[10:18]), (str(NOW), "67be3625"))
        self.assertTrue(ids.is_item_id(i))

    def test_the_session_is_taken_whole_or_as_its_first_eight(self):
        for sid in ("67be3625", "67BE3625-1111", SID):
            self.assertEqual(ids.new_item_id(NOW, sid)[10:18], "67be3625", sid)

    def test_no_session_no_id(self):
        for sid in ("", None, "67be362", "session_01YKXwAB"):
            with self.assertRaises(ValueError, msg=repr(sid)):
                ids.new_item_id(NOW, sid)

    def test_the_seconds_are_the_clock_as_given(self):
        self.assertTrue(ids.new_item_id(NOW + 0.9, SID).startswith(str(NOW)))

    def test_two_in_one_second_differ_by_the_random_hex_alone(self):
        # The draws are fixed: 16 real bits would repeat now and then.
        with mock.patch("secrets.token_hex", side_effect=["7a62", "0b1c"]) as draw:
            got = [ids.new_item_id(NOW, SID) for _ in range(2)]
        self.assertEqual(got, [f"{NOW}67be36257a62", f"{NOW}67be36250b1c"])
        self.assertEqual(draw.call_args_list, [mock.call(2)] * 2)

    def test_an_id_of_either_length_is_recognised_and_nothing_between(self):
        for good in ("1790836842077c62eb", "1790836842077c62eb7a62"):
            self.assertTrue(ids.is_item_id(good), good)
        for bad in ("1790836842077c62eb7a", "1790836842077c62eb7a6", "1790836842077c62eb7a62f", "1790836842077c62e",
                    "1790836842077C62EB", "1790836842077c62eb\n", " 1790836842077c62eb", "", None):
            self.assertFalse(ids.is_item_id(bad), repr(bad))

    def test_the_jq_copy_in_worklist_is_this_pattern(self):
        text = (Path(__file__).resolve().parent.parent / "bin" / "worklist").read_text()
        self.assertEqual(re.findall(r"(?m)^ITEM_ID='([^']*)'$", text), [ids.ITEM_ID])

    def test_roll_stamp(self):
        at = datetime.datetime(2026, 10, 2, 5, 41, 7, tzinfo=datetime.timezone.utc)
        self.assertEqual(ids.get_roll_stamp(at), "20261002t054107z")


if __name__ == "__main__":
    unittest.main()
