"""Calculator must stay fast and safe."""
import time, unittest
from kai.tools.tools import execute_tool


def calc(expr):
    return execute_tool("calculate", {"expression": expr})


class CalculatorTests(unittest.TestCase):
    def test_normal_math_still_works(self):
        self.assertEqual(calc("(2 + 3) * 4"), "20")
        self.assertEqual(calc("25 * 4"), "100")
        self.assertEqual(calc("10 / 4"), "2.5")
        self.assertEqual(calc("7 // 2"), "3")
        self.assertEqual(calc("2 ** 10"), "1024")
        self.assertEqual(calc("2 ** -1"), "0.5")
        self.assertEqual(calc("2 ** 1000")[:6], "107150")   # big but fine

    def test_huge_powers_are_refused_quickly(self):
        for expr in ("9**9**9**9", "2**100000", "((9**100)**100)**100", "10**10**10"):
            start = time.time()
            result = calc(expr)
            self.assertTrue(result.startswith("Error:"), (expr, result))
            self.assertLess(time.time() - start, 1.0, expr)

    def test_long_expression_refused(self):
        self.assertTrue(calc("1+" * 150 + "1").startswith("Error:"))

    def test_divide_by_zero_is_an_error_not_a_crash(self):
        self.assertTrue(calc("1/0").startswith("Error:"))

    def test_letters_still_blocked(self):
        self.assertTrue(calc("__import__('os')").startswith("Error:"))


if __name__ == "__main__":
    unittest.main()


class ToolArgumentTests(unittest.TestCase):
    def test_bad_number_from_model_is_an_error_not_a_crash(self):
        result = execute_tool("list_files", {"max_results": "many"})
        self.assertTrue(result.startswith("Error:"), result)

    def test_bad_number_for_read_file_is_an_error(self):
        result = execute_tool("read_file", {"file_path": "x.txt", "max_lines": "all"})
        self.assertTrue(result.startswith("Error:"), result)

    def test_unclear_boolean_is_an_error_not_a_silent_overwrite(self):
        result = execute_tool("write_file", {"file_path": "t.txt", "content": "x", "append": "maybe"})
        self.assertTrue(result.startswith("Error:"), result)
        self.assertIn("true or false", result)


class ReadFileLimitTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from kai.tools import tools
        self.tools = tools
        self.old_root = tools.WORKSPACE_ROOT
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        tools.WORKSPACE_ROOT = self.tmp

    def tearDown(self):
        self.tools.WORKSPACE_ROOT = self.old_root

    def test_a_very_large_file_is_cut_short(self):
        (self.tmp / "big.txt").write_text("x" * (self.tools.MAX_READ_CHARS + 5000), encoding="utf-8")
        text = self.tools.read_file("big.txt")
        self.assertLess(len(text), self.tools.MAX_READ_CHARS + 200)
        self.assertIn("truncated", text)

    def test_binary_file_is_refused_with_a_clear_message(self):
        (self.tmp / "blob.bin").write_bytes(b"\x00\x01\x02binary")
        with self.assertRaises(ValueError) as cm:
            self.tools.read_file("blob.bin")
        self.assertIn("binary", str(cm.exception))

    def test_max_lines_still_works(self):
        (self.tmp / "small.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
        text = self.tools.read_file("small.txt", max_lines=2)
        self.assertTrue(text.startswith("one\ntwo"))
        self.assertIn("truncated", text)


class TimezoneTests(unittest.TestCase):
    def test_known_zone_and_utc(self):
        from kai.tools import tools
        self.assertIn("UTC", tools.get_current_time("UTC"))

    def test_bad_name_gives_clear_error(self):
        from kai.tools import tools
        with self.assertRaises(ValueError) as cm:
            tools.get_current_time("Nowhere/Land")
        self.assertIn("Unknown timezone", str(cm.exception))

    def test_missing_database_tells_user_to_install_tzdata(self):
        from kai.tools import tools
        from unittest import mock
        from zoneinfo import ZoneInfoNotFoundError
        with mock.patch.object(tools, "ZoneInfo", side_effect=ZoneInfoNotFoundError("x")):
            with self.assertRaises(ValueError) as cm:
                tools.get_current_date("Asia/Tokyo")
        self.assertIn("pip install tzdata", str(cm.exception))


class ReminderToolTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from kai.tools import tools
        from kai.tools.reminders import ReminderStore

        self.tools = tools
        self.tmp_dir = tempfile.mkdtemp()
        self.store = ReminderStore(Path(self.tmp_dir) / "reminders.json")
        tools.REMINDER_STORE = self.store

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_set_and_list_reminder(self):
        res = self.tools.execute_tool("set_reminder", {"message": "drink water", "in_minutes": 10})
        self.assertIn("Reminder set for", res)
        self.assertIn("drink water", res)

        list_res = self.tools.execute_tool("list_reminders", {})
        self.assertIn("drink water", list_res)
        self.assertIn("Upcoming Reminders", list_res)

    def test_set_reminder_aliases(self):
        # Test time_str alias and day
        res = self.tools.execute_tool(
            "set_reminder",
            {"message": "interview", "time_str": "09:00", "day": "tomorrow"}
        )
        self.assertIn("Reminder set for", res)
        self.assertIn("interview", res)

        # Test minutes alias
        res2 = self.tools.execute_tool(
            "set_reminder",
            {"message": "stretch", "minutes": 15}
        )
        self.assertIn("Reminder set for", res2)

    def test_delete_reminder_with_alias(self):
        res = self.tools.execute_tool("set_reminder", {"message": "temp item", "in_minutes": 5})
        import re
        rem_id = re.search(r"ID: (rem_[a-f0-9]+)", res).group(1)

        # Delete using "id" alias
        del_res = self.tools.execute_tool("delete_reminder", {"id": rem_id})
        self.assertIn(f"Reminder {rem_id} deleted", del_res)

        # Verify no longer listed
        list_res = self.tools.execute_tool("list_reminders", {})
        self.assertNotIn("temp item", list_res)

    def test_routine_tool(self):
        res = self.tools.execute_tool(
            "set_reminder",
            {"message": "check job portals", "time": "09:00", "frequency": "weekday"}
        )
        self.assertIn("Routine 'check job portals' created", res)
        self.assertIn("weekday at 09:00", res)

        list_res = self.tools.execute_tool("list_reminders", {})
        self.assertIn("Recurring Routines:", list_res)
        self.assertIn("check job portals", list_res)

    def test_tools_exposed_to_openai_and_gemini_format(self):
        openai_tools = self.tools.get_openai_tools()
        names = [t["function"]["name"] for t in openai_tools]
        self.assertIn("set_reminder", names)
        self.assertIn("list_reminders", names)
        self.assertIn("delete_reminder", names)

        # Check Gemini conversion
        from kai.core.assistant import Assistant
        from kai.core.config import Config
        a = Assistant(Config())
        gemini_tools = a._gemini_tools_payload(openai_tools)
        self.assertIsNotNone(gemini_tools)
        g_names = [d["name"] for d in gemini_tools[0]["functionDeclarations"]]
        self.assertIn("set_reminder", g_names)
        self.assertIn("list_reminders", g_names)
        self.assertIn("delete_reminder", g_names)

    def test_desktop_tool_filters_extra_args_and_coerces_bool_false(self):
        from unittest import mock
        from kai.tools.tools import execute_tool, register_desktop_tools

        register_desktop_tools(True)
        try:
            with mock.patch("desktop.execute_desktop_tool", return_value="ok") as mock_exec:
                res = execute_tool(
                    "move_file",
                    {
                        "source_path": "a.txt",
                        "destination_path": "b.txt",
                        "overwrite": "false",
                        "hallucinated_extra": 123,
                    },
                )
            self.assertEqual(res, "ok")
            called_args = mock_exec.call_args[0][1]
            self.assertIs(called_args["overwrite"], False)
            self.assertNotIn("hallucinated_extra", called_args)
        finally:
            register_desktop_tools(False)


class ListFilesTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        from kai.tools import tools
        self.tools = tools
        self.old_root = tools.WORKSPACE_ROOT
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        tools.WORKSPACE_ROOT = self.tmp
        (self.tmp / "a.py").write_text("print('a')", encoding="utf-8")
        (self.tmp / "sub").mkdir()
        (self.tmp / "sub" / "note.txt").write_text("hello", encoding="utf-8")

    def tearDown(self):
        import shutil
        self.tools.WORKSPACE_ROOT = self.old_root
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_normal_patterns_still_work(self):
        import json
        py_files = json.loads(self.tools.list_files(pattern="*.py"))
        self.assertEqual([f["path"] for f in py_files], ["a.py"])

        txt_files = json.loads(self.tools.list_files(pattern="**/*.txt"))
        self.assertEqual([f["path"] for f in txt_files], ["sub/note.txt"])

    def test_parent_traversal_pattern_rejected_before_glob(self):
        from pathlib import Path
        from unittest import mock
        with mock.patch.object(Path, "glob", side_effect=AssertionError("glob should not run")):
            with self.assertRaises(ValueError):
                self.tools.list_files(pattern="../../**/*")

    def test_absolute_drive_pattern_rejected_before_glob(self):
        from pathlib import Path
        from unittest import mock
        with mock.patch.object(Path, "glob", side_effect=AssertionError("glob should not run")):
            with self.assertRaises(ValueError):
                self.tools.list_files(pattern=r"C:\*")

