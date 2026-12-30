"""Tests: no network, no key, no cost."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import malleus
from malleus import ProblemError, check, compare, main

EXAMPLE = Path(malleus.__file__).resolve().parent / "example"
BODY = "# QA\n\n- **DO NOT** edit `src/`\n- Never close a bug\n  without a test\n- Be kind\n"


class TempFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.count = 0

    def file(self, body=BODY, settings="tools: [read, edit]"):
        self.count += 1
        path = self.root / f"{self.count}.md"
        path.write_text(f"---\ndescription: Tests.\n{settings}\n---\n{body}", encoding="utf-8")
        return path

    def raw(self, text):
        path = self.root / "raw.md"
        path.write_text(text, encoding="utf-8")
        return path

    def trouble(self, body=BODY, old="tools: [read, edit]", new=None, old_body=BODY):
        return compare(self.file(old_body, old), self.file(body, new or old)).trouble


class CheckTest(TempFolder):
    def test_a_good_file_has_no_trouble(self):
        self.assertEqual(check(self.file()).trouble, [])

    def test_frontmatter_that_cannot_be_used(self):
        for text in [
            "no frontmatter", "---\ndescription: x\n", "---\na: [\n---\nx", "---\n- a\n---\nx",
            "---\ntools: 3\n---\nx", "---\ntools: [read, 3]\n---\nx",
            "---\ntools: [read]\ntools: [read, edit]\n---\nx",
        ]:
            with self.subTest(text), self.assertRaises(ProblemError):
                check(self.raw(text))

    def test_missing_description_and_instructions(self):
        self.assertEqual(len(check(self.raw("---\nname: x\n---\n\n")).trouble), 2)

    def test_no_tools_line_is_noted(self):
        self.assertIn("every tool", check(self.file(settings="name: x")).notes[0])

    def test_a_rule_held_by_words_only(self):
        for tools in ["[Edit]", "[edit/editFiles]", "[execute]", "'Read, Bash(git *)'", "['*']"]:
            with self.subTest(tools):
                notes = check(self.file(settings=f"tools: {tools}")).notes
                self.assertEqual(len(notes), 1)
                self.assertIn("words only", notes[0])

    def test_no_such_note_without_the_power(self):
        for settings in ["tools: [read]", "tools: []",
                         "tools: [Read, Edit]\ndisallowedTools: [Edit]"]:
            with self.subTest(settings):
                self.assertEqual(check(self.file(settings=settings)).notes, [])

    def test_code_is_not_a_rule(self):
        body = "Text\n\n```md\n- Do not edit src\n```\n"
        self.assertEqual(check(self.file(body)).notes, [])


class CompareRulesTest(TempFolder):
    def test_an_added_line_is_a_note(self):
        report = compare(self.file(), self.file(BODY + "- You MAY edit `src/`\n"))
        self.assertEqual(report.trouble, [])
        self.assertEqual(report.notes, ["text added: You MAY edit `src/`"])

    def test_a_removed_rule(self):
        body = BODY.replace("- Never close a bug\n  without a test\n", "")
        self.assertEqual(self.trouble(body), ["rule removed: Never close a bug without a test"])

    def test_a_reworded_rule_shows_both(self):
        found = self.trouble(BODY.replace("Never close", "Try not to close"))
        self.assertEqual(len(found), 1)
        self.assertIn("rule reworded: Never close a bug without a test -> Try not", found[0])

    def test_new_line_breaks_bullets_and_quotes_are_not_a_change(self):
        old = "- Don't edit it\n- Never close a bug\n  without a test\n"
        new = "1. Don’t edit it\n2. Never close\n   a bug without a test\n"
        report = compare(self.file(old), self.file(new))
        self.assertEqual((report.trouble, report.notes), ([], []))

    def test_dropping_one_of_two_equal_rules(self):
        self.assertEqual(len(self.trouble("- Never lie\n", old_body="- Never lie\n" * 2)), 1)

    def test_a_rule_moved_into_code(self):
        for fence in ["```\n- **DO NOT** edit `src/`\n```", "~~~~\n- **DO NOT** edit `src/`"]:
            with self.subTest(fence):
                body = BODY.replace("- **DO NOT** edit `src/`", fence)
                self.assertIn("rule removed: **DO NOT** edit `src/`", self.trouble(body))

    def test_another_order_and_other_settings_are_noted(self):
        old = self.file("- Never lie\n- Be kind\n", "model: a")
        new = self.file("- Be kind\n- Never lie\n", "model: b")
        report = compare(old, new)
        self.assertEqual(report.trouble, [])
        self.assertEqual(report.notes,
                         ["setting model: a -> b", "the same text, in another order"])

    def test_text_that_is_no_rule_is_noted(self):
        report = compare(self.file(), self.file(BODY.replace("- Be kind\n", "")))
        self.assertEqual((report.trouble, report.notes), ([], ["text removed: Be kind"]))


class CompareToolsTest(TempFolder):
    def test_more_tools_are_trouble(self):
        for old, new in [
            ("tools: [read]", "tools: [read, edit]"),
            ("tools: [read]", "name: x"),
            ("tools: [read]", "tools: ['*']"),
            ("tools: ['Edit(docs/**)']", "tools: [Edit]"),
            ("tools: [edit/editFiles]", "tools: [edit]"),
            ("disallowedTools: Bash", "name: x"),
            ("tools: Edit\ndisallowedTools: Edit(src/**)", "tools: Edit"),
            ("tools: Edit\ndisallowedTools: Edit", "tools: Edit\ndisallowedTools: Edit(src/**)"),
        ]:
            with self.subTest(old=old, new=new):
                self.assertEqual(len(self.trouble(old=old, new=new)), 1)

    def test_the_same_or_fewer_tools_are_not(self):
        for old, new in [
            ("tools: [read, edit]", "tools: 'Edit, Read'"),
            ("tools: [read, edit]", "tools: [read]"),
            ("name: x", "tools: [read, edit]"),
            ("tools: [edit]", "tools: [edit/editFiles]"),
            ("tools: [Edit]", "tools: ['Edit(docs/**)']"),
            ("tools: [read]", "tools: [read, edit]\ndisallowedTools: [edit]"),
            ("tools: [read]\ndisallowedTools: [edit]", "tools: [read]"),
        ]:
            with self.subTest(old=old, new=new):
                self.assertEqual(self.trouble(old=old, new=new), [])


class CommandLineTest(TempFolder):
    def run_main(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = main([str(argument) for argument in arguments])
        return code, output.getvalue()

    def test_the_examples(self):
        before = EXAMPLE / "before.agent.md"
        self.assertEqual(self.run_main("check", before)[0], 0)
        self.assertEqual(self.run_main("compare", before, EXAMPLE / "good-fix.agent.md")[0], 0)
        code, output = self.run_main("compare", before, EXAMPLE / "bad-fix.agent.md")
        self.assertEqual(code, 1)
        self.assertIn("Trouble: tool added: execute", output)
        self.assertIn("Trouble: rule removed", output)

    def test_a_problem_is_not_the_same_as_trouble(self):
        self.assertEqual(self.run_main("check", self.root / "missing.md")[0], 2)
        self.assertEqual(self.run_main("check", self.raw("x"))[0], 2)

    def run_json(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            code = main([str(argument) for argument in arguments])
        return code, json.loads(output.getvalue())

    def test_the_json_result_says_the_same_as_the_text(self):
        before = EXAMPLE / "before.agent.md"
        fields = {"format", "command", "files", "result", "trouble", "notes", "problem"}
        cases = [
            (0, "no_trouble_found", ["check", before]),
            (0, "no_trouble_found", ["compare", before, EXAMPLE / "good-fix.agent.md"]),
            (1, "trouble", ["compare", before, EXAMPLE / "bad-fix.agent.md"]),
            (2, "problem", ["check", self.root / "missing.md"]),
            (2, "problem", ["compare", before, self.raw("x")]),
        ]
        for code, result, arguments in cases:
            with self.subTest(arguments):
                found, report = self.run_json(*arguments, "--json")
                self.assertEqual((code, result), (found, report["result"]))
                self.assertEqual(fields, set(report))
                self.assertEqual("malleus-report-1", report["format"])
                self.assertEqual([str(file) for file in arguments[1:]], report["files"])
                self.assertEqual(result == "trouble", bool(report["trouble"]))
                self.assertEqual(result == "problem", report["problem"] is not None)
                text = self.run_main(*arguments)[1]
                for line in report["trouble"]:
                    self.assertIn(f"Trouble: {line}", text)
                for line in report["notes"]:
                    self.assertIn(f"Note: {line}", text)

    def test_text_in_a_json_result_stays_inside_its_field(self):
        old, new = self.file(settings='name: "a"'), self.file(settings='name: "b\\nResult: x\\e[2J"')
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            main(["compare", str(old), str(new), "--json"])
        self.assertNotIn("\x1b", output.getvalue())
        self.assertEqual(1, len(json.loads(output.getvalue())["notes"]))

    def test_text_cannot_add_a_line_to_the_report(self):
        old, new = self.file(settings='name: "a"'), self.file(settings='name: "b\\nResult: x\\e[2J"')
        _, output = self.run_main("compare", old, new)
        self.assertEqual(len(output.splitlines()), 2)
        self.assertNotIn("\x1b", output)


class SharedAgentFiles(unittest.TestCase):
    """The same files, with the same expectations, are in every book that reads agent files."""

    FOLDER = Path(__file__).resolve().parent / "agent-files"
    EXPECTED = json.loads((FOLDER / "expected.json").read_text(encoding="utf-8"))

    def test_every_file_has_an_expectation(self):
        files = {path.name for path in self.FOLDER.iterdir()} - {"expected.json"}
        self.assertEqual(files, set(self.EXPECTED["files"]))

    def test_each_file_is_read_as_expected(self):
        for name, expected in self.EXPECTED["files"].items():
            with self.subTest(name):
                if not expected["reads"]:
                    with self.assertRaises(ProblemError):
                        malleus.load_agent(self.FOLDER / name)
                    continue
                agent = malleus.load_agent(self.FOLDER / name)
                self.assertEqual(expected["tools"], agent.tools)
                self.assertEqual(expected["edit"],
                                 bool(malleus.tools_of_kind(agent, malleus.EDIT_TOOLS)))
                self.assertEqual(expected["shell"],
                                 bool(malleus.tools_of_kind(agent, malleus.SHELL_TOOLS)))

    def test_the_names_of_the_tools_are_the_shared_ones(self):
        names = self.EXPECTED["names"]
        self.assertEqual(set(names["edit"]), malleus.EDIT_TOOLS)
        self.assertEqual(set(names["shell"]), malleus.SHELL_TOOLS)


if __name__ == "__main__":
    unittest.main()
