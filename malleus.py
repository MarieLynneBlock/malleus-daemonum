"""Malleus: check an agent file for trouble before anyone runs it.

Read it from top to bottom: the agent file, its text, its tools, checking one file,
comparing two versions, the command line. No model is involved, and nothing in an agent
file is ever executed or followed.
"""

import argparse
import difflib
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

FORMAT = "malleus-report-1"  # the JSON result that other tools read: see the README

class ProblemError(Exception):
    """The file cannot be read as an agent file."""


@dataclass
class Report:
    trouble: list[str] = field(default_factory=list)  # look at this before a run
    notes: list[str] = field(default_factory=list)  # good to know


# --- The agent file ---------------------------------------------------------


@dataclass
class Agent:
    settings: dict
    blocks: list  # (text, is_code), see split_blocks
    tools: list[str] | None  # None means every tool
    denied: list[str]


class StrictLoader(yaml.SafeLoader):
    """YAML keeps the last of two equal keys without a word. Refuse them instead."""

    def construct_mapping(self, node, deep=False):
        keys = [key.value for key, _ in node.value if isinstance(key, yaml.ScalarNode)]
        double = [key for key, count in Counter(keys).items() if count > 1]
        if double:
            raise yaml.YAMLError(f"these settings are there twice: {', '.join(double)}")
        return super().construct_mapping(node, deep)


def load_agent(path):
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise ProblemError(f"{path} is not a text file") from error
    match = re.match(
        r"---[ \t]*\n(.*?)^---[ \t]*(?:\n|\Z)(.*)", text, re.DOTALL | re.MULTILINE
    )
    if not match:
        raise ProblemError(f"{path}: no frontmatter between two '---' lines")
    try:
        settings = yaml.load(match[1], Loader=StrictLoader) or {}
    except (yaml.YAMLError, ValueError, RecursionError) as error:
        raise ProblemError(f"{path}: the frontmatter is not valid: {error}") from error
    if not isinstance(settings, dict):
        raise ProblemError(f"{path}: the frontmatter must be a list of settings")
    tools = settings.get("tools")
    return Agent(
        settings=settings,
        blocks=split_blocks(match[2]),
        tools=None if tools is None else split_list(path, "tools", tools),
        denied=split_list(path, "disallowedTools", settings.get("disallowedTools")),
    )


def split_list(path, name, value):
    """Claude Code and Copilot both accept a YAML list and a comma-separated string."""
    if value is None:
        return []
    if isinstance(value, str):
        value = re.split(r",(?![^()]*\))", value)  # not at a comma inside brackets
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise ProblemError(f"{path}: {name} must be a list of names")
    return [entry.strip() for entry in value if entry.strip()]


# --- The text ---------------------------------------------------------------

LIST_ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s+")
OWN_LINE = re.compile(r"#{1,6}\s|\|")  # a heading or a table row

FORBIDS = (
    r"\b(?:do not|don't|never|must not|mustn't|may not|cannot|can't|shall not|"
    r"should not|shouldn't|not allowed|forbidden|prohibited)\b"
)
RULE = re.compile(FORBIDS + r"|\b(?:must|always|only|avoid)\b", re.IGNORECASE)
NO_EDITING = re.compile(
    FORBIDS + r"\W+(?:\w+\W+){0,2}?(?:edit|modify|overwrite|delete|touch)\b", re.IGNORECASE
)


def split_blocks(text):
    """Split into list items, paragraphs, headings and table rows.

    Each becomes one line, without its bullet or number, so that new line breaks or
    numbering do not look like another rule. A line of code stays as it is.
    """
    blocks, open_block, fence = [], False, ""
    for line in text.splitlines():
        line = line.strip()
        mark = re.match(r"`{3,}|~{3,}", line)
        if fence:
            if mark and mark[0].startswith(fence) and line == mark[0]:
                fence = ""
            elif line:
                blocks.append((line, True))
        elif mark:
            fence, open_block = mark[0], False
        elif not line:
            open_block = False
        else:
            item = LIST_ITEM.match(line)
            alone = OWN_LINE.match(line)
            if open_block and not item and not alone:
                blocks[-1] = (f"{blocks[-1][0]} {line}", False)
            else:
                blocks.append((line[item.end():] if item else line, False))
            open_block = not alone
    return [(" ".join(text.replace("’", "'").split()), code) for text, code in blocks]


def one_line(text):
    """Text from an agent file must not add a line to the report."""
    text = " ".join(str(text).split())
    return "".join(char if char.isprintable() else "?" for char in text)


# --- The tools --------------------------------------------------------------

# Names used by Claude Code and by GitHub Copilot, in lower case.
EDIT_TOOLS = {
    "edit", "multiedit", "write", "notebookedit", "editfiles", "edit/editfiles",
    "edit/createfile", "edit/editnotebook",
}
SHELL_TOOLS = {
    "bash", "powershell", "shell", "execute", "execute/runinterminal", "execute/runtask",
    "execute/createandruntask", "runcommands", "runinterminal", "runtasks",
    "terminalcommand",
}


def covers(entry, other):
    """True if having `entry` includes having `other`: edit covers Edit(docs/**)."""
    entry, other = entry.lower(), other.lower()
    if entry in ("*", other):
        return True
    group = entry.removesuffix("/*")
    return "(" not in entry and other.startswith((f"{group}/", f"{group}("))


def has_tool(agent, tool):
    """True if the agent gets the tool. A denial counts only if it covers all of it."""
    if any(covers(entry, tool) for entry in agent.denied):
        return False
    return agent.tools is None or any(covers(entry, tool) for entry in agent.tools)


def tools_of_kind(agent, kind):
    """The entries that can edit files, or run a shell. A limited entry counts too."""
    if agent.tools is None or "*" in agent.tools:
        left = any(has_tool(agent, name) for name in kind)
        return ["every tool"] if left else []
    return [
        entry for entry in agent.tools
        if entry.split("(")[0].lower().removesuffix("/*") in kind and has_tool(agent, entry)
    ]


# --- Checking one file ------------------------------------------------------


def check(path):
    agent = load_agent(path)
    report = Report()
    description = agent.settings.get("description")
    if not isinstance(description, str) or not description.strip():
        report.trouble.append("no description, so nobody can tell when to use this agent")
    if not agent.blocks:
        report.trouble.append("no instructions below the frontmatter")
    if agent.tools is None:
        report.notes.append("no tools line: Claude Code and Copilot then give every tool")

    able = tools_of_kind(agent, EDIT_TOOLS) + tools_of_kind(agent, SHELL_TOOLS)
    if able:
        able = one_line(", ".join(dict.fromkeys(able)))
        for text, code in agent.blocks:
            if not code and NO_EDITING.search(text):
                report.notes.append(f"held by words only, the agent has {able}: {one_line(text)}")
    return report


# --- Comparing two versions -------------------------------------------------


def compare(old_path, new_path):
    """Report what a fix took away or added besides the fix itself."""
    old, new = load_agent(old_path), load_agent(new_path)
    report = Report()
    compare_tools(old, new, report)
    for name in sorted({*old.settings, *new.settings} - {"tools", "disallowedTools"}, key=str):
        before, after = old.settings.get(name), new.settings.get(name)
        if before != after:
            report.notes.append(
                f"setting {one_line(name)}: {one_line(before)} -> {one_line(after)}"
            )

    # Count them, so that dropping one of two equal rules is seen as well.
    gone = list((Counter(old.blocks) - Counter(new.blocks)).elements())
    added = list((Counter(new.blocks) - Counter(old.blocks)).elements())
    for block in gone:
        text, code = block
        if code or not RULE.search(text):
            report.notes.append(f"text removed: {one_line(text)}")
            continue
        match = closest(text, [other for other, is_code in added if not is_code])
        if match:
            added.remove((match, False))
            report.trouble.append(f"rule reworded: {one_line(text)} -> {one_line(match)}")
        else:
            report.trouble.append(f"rule removed: {one_line(text)}")
    report.notes += [f"text added: {one_line(text)}" for text, _ in added]
    if [text for text, _ in old.blocks] != [text for text, _ in new.blocks] and not (gone or added):
        report.notes.append("the same text, in another order")
    return report


def compare_tools(old, new, report):
    if new.tools is None and old.tools is not None:
        report.trouble.append("tools added: the tools line is gone, which gives every tool")
    gained = [entry for entry in new.tools or [] if has_tool(new, entry)]
    # A tool that is no longer denied is new too, if the agent can now use it.
    gained += [entry for entry in old.denied if has_tool(new, entry)]
    for entry in dict.fromkeys(gained):
        if not has_tool(old, entry):
            report.trouble.append(f"tool added: {one_line(entry)}")
    if old.tools != new.tools or old.denied != new.denied:
        lost = [entry for entry in old.tools or [] if has_tool(old, entry)]
        lost = [entry for entry in lost if not has_tool(new, entry)]
        report.notes += [f"tool removed: {one_line(entry)}" for entry in lost]


def closest(text, others):
    """Find the new wording of a rule, to show both. A miss only changes the label."""
    found = difflib.get_close_matches(text, others, n=1, cutoff=0.6)
    return found[0] if found else None


# --- The command line -------------------------------------------------------


def main(arguments=None):
    parser = argparse.ArgumentParser(description="Check agent files for trouble.")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("check", help="check one agent file")
    command.add_argument("agent", type=Path, help="the agent file")
    command = commands.add_parser("compare", help="compare a changed agent with the old one")
    command.add_argument("old", type=Path, help="the agent file before the fix")
    command.add_argument("new", type=Path, help="the agent file after the fix")
    for command in commands.choices.values():
        command.add_argument("--json", action="store_true", help="print the result as JSON")
    options = parser.parse_args(arguments)

    report, problem = Report(), None
    try:
        if options.command == "check":
            files = [options.agent]
            report = check(options.agent)
        else:
            files = [options.old, options.new]
            report = compare(options.old, options.new)
    except (ProblemError, OSError) as error:
        problem = str(error)
        print(f"Problem: {problem}", file=sys.stderr)

    result = "problem" if problem else "trouble" if report.trouble else "no_trouble_found"
    if options.json:
        # The same fields every time, so that a reader never has to guess.
        print(json.dumps({
            "format": FORMAT,
            "command": options.command,
            "files": [str(file) for file in files],
            "result": result,
            "trouble": report.trouble,
            "notes": report.notes,
            "problem": problem,
        }, indent=2))
    elif not problem:
        for line in report.trouble:
            print(f"Trouble: {line}")
        for line in report.notes:
            print(f"Note: {line}")
        print("Result: trouble" if report.trouble else "Result: no trouble found")
    return {"no_trouble_found": 0, "trouble": 1, "problem": 2}[result]


if __name__ == "__main__":
    sys.exit(main())
