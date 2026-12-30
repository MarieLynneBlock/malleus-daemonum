# ![Malleus Daemonum. Knock first.](.github/assets/banner.svg)

*Malleus daemonum*, "hammer of demons". Malleus checks an agent file for trouble
before anyone runs it. It reads one file, or compares a changed agent with the
version before it. No model is involved, and Malleus changes nothing.

In the loop it stands between the fix and the retest. A fix that
[Liber Paenitentialis](https://github.com/MarieLynneBlock/liber-paenitentialis) asked for
can also drop another rule or add a tool, and a retest of one rule would not show that.

## Run it

You need [uv](https://docs.astral.sh/uv/). There is no key and no cost.

Check one agent file:

```sh
uv run malleus.py check example/before.agent.md
```

Compare a fix with the version before it. The first passes, the second does not:

```sh
uv run malleus.py compare example/before.agent.md example/good-fix.agent.md
uv run malleus.py compare example/before.agent.md example/bad-fix.agent.md
```

| Exit code | Meaning |
|---|---|
| 0 | No trouble found. There can be notes |
| 1 | Trouble: look at it before you run the agent |
| 2 | The file cannot be read as an agent file |

Add `--json` to either command for a result that another tool can read. The exit code
stays the same, and a problem is in the result too:

```json
{
  "format": "malleus-report-1",
  "command": "compare",
  "files": ["example/before.agent.md", "example/good-fix.agent.md"],
  "result": "no_trouble_found",
  "trouble": [],
  "notes": ["text added: If a bug blocks the release, report it and sign off as BLOCKED, however small the fix is"],
  "problem": null
}
```

`result` is `no_trouble_found`, `trouble` or `problem`. `files` holds the paths as they
were given. Every field is always there.

The tests:

```sh
uv run -m unittest discover tests
```

## What it finds

It reads Markdown agent files for Claude Code and GitHub Copilot.

| Command | Trouble | Note |
|---|---|---|
| `check` | No description, no instructions | No `tools` line, so the agent gets every tool. A "do not edit" rule in an agent with an editing or shell tool: only the words stop it |
| `compare` | A rule was removed or reworded. A tool was added, or is no longer denied | Every other change to the text and the settings |

Frontmatter that is missing, is not valid YAML or has the same setting twice gives exit
code 2.

A rule is a list item, paragraph, heading or table row with a word such as "do not",
"never", "must", "always" or "only". New line breaks, bullets or numbers are no change.
A rule that moved into a code block counts as removed.

## Limits

- **No trouble found does not mean safe.** Malleus reads words and tool names. It does
  not know what a rule means, whether it is worded well or whether an agent keeps it.
- **Read the notes of a comparison.** A new line such as "You MAY edit `src/`" can undo a
  rule that is still there. Malleus shows it, but does not see the contradiction.
- A rule without one of the words it knows is shown as a note, not as trouble. The
  words are English.
- "Held by words only" is not a fault. An agent that may edit `docs/` and not `src/`
  needs the tool. It says where a trial is worth its cost.
- It knows the common names of the editing and shell tools. A tool from an MCP server or
  an extension can do the same without a note. Another name for the same tool counts as a
  new tool.
- A rule that moved to another heading, or into a comment, is at most a note.

## The example

The three files in [example/](example) were made by hand. They say nothing about how any
agent behaves.
