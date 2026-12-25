# Omnic Studio

Edit, inspect, and run `.poly` programs in VS Code. A `.poly` program contains
blocks written in different languages. Omnic runs each block in its own
runtime and passes data between them through a `shared` container.

Supported languages in this release: **Python**, **JavaScript (Node.js)**,
**HTML** and **CSS** for pages, and **C** (compiled with gcc, under a `[c]`
header).

Omnic Studio comes with its own copy of the Omnic runner, so there is nothing
else to install from Omnic. You need **Python 3.10 or newer** and, for
JavaScript blocks, **Node.js 20 or newer**. Run **Omnic: Open Setup Guide**
for step-by-step help.

The extension does not contain its own language logic: everything it shows
comes from that runner, through the documented `omnic` command interface.

## Install on Windows

The source checkout is not itself a VS Code installer. If a matching VSIX is
attached to a [GitHub Release](https://github.com/Vaibhav221207/Omnic-Source/releases),
download it. Otherwise build the extension from the source checkout using
`python dev.py build` at the repository root (requires npm and internet access
for build dependencies). See the [build instructions](../docs/RELEASING.md)
for prerequisites and package checks. The resulting file is
`dist/omnic-studio-0.8.0.vsix`.

In VS Code's Extensions view choose **...** then **Install from VSIX...** and
select the VSIX file you actually downloaded or built. After installation,
run **Omnic: Check Runtimes** and **Omnic: Open Setup Guide** from the Command
Palette. The packaged VSIX bundles the Omnic runner; it requires Python and
Node.js for JavaScript programs, but not a separate pip install.

## What you get

- **Readable language boundaries.** Each statement gets a coloured bar in the
  margin and a short label such as `Python · header` or
  `JavaScript · inferred from names`. Labels are text, so they do not rely on
  colour.
- **Syntax highlighting.** Under a `[python]` or `[javascript]` header the
  real Python or JavaScript highlighting is used. Elsewhere a neutral set of
  rules colours what both languages share.
- **Problems before you run.** A statement that could be more than one
  language is underlined with an explanation and quick fixes (`Ctrl+.`) that
  add a tag or a header. Syntax errors and unknown headers are marked on their
  own lines.
- **Hover for reasons.** Hover over a statement to see why its language was
  chosen and which languages were candidates.
- **Run with labelled output.** The ▶ **Omnic: Run Program** button at the
  top right of the editor, or `Ctrl+Alt+R`, runs the file. Output appears in
  an **Omnic** terminal tab, coloured by language, with a `[python]`,
  `[javascript]`, or `[c]` label per line. `Ctrl+C` in that tab stops the run.
  An error is marked on its original line. Set `omnic.run.showIn` to `output`
  to use the Omnic output panel instead.
- **Servers keep running.** A program that starts a web server stays up after
  its last line. The terminal says it is still running; `Ctrl+C` there, or
  `Ctrl+Alt+K`, stops it.
- **Runtime help.** **Omnic: Check Runtimes** lists each language, the version
  found, and what to install if something is missing.

## Commands and keys

| Command | Key | What it does |
| --- | --- | --- |
| Omnic: Run Program | `Ctrl+Alt+R` | Saves and runs the current `.poly` file. |
| Omnic: Stop Running Program | `Ctrl+Alt+K` | Stops the run and its workers. |
| Omnic: Inspect Language Choices | `Ctrl+Alt+I` | Writes the full inspection report to the Omnic panel. Runs nothing. |
| Omnic: Check Runtimes | | Shows which runtimes are installed. |
| Omnic: Show Output | | Opens the Omnic panel. |
| Omnic: Open Setup Guide | | Opens the bundled setup instructions. |

On macOS use `Cmd` in place of `Ctrl`.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `omnic.python` | empty | The `python.exe` that runs Omnic and your Python blocks. Set it to a virtual environment's Python when your program needs its packages. Empty means `py -3`, then `python`. |
| `omnic.command` | empty | Only if you installed Omnic yourself with pip and want that copy used instead of the bundled one. |
| `omnic.inspect.trigger` | `onType` | When to refresh language choices: `onType`, `onSave`, or `manual`. |
| `omnic.predict` | `true` | Predict the language of lines valid in both languages from nearby code. Predicted lines get a blue mark; add a tag if one is wrong. Off: every such line is asked about. |
| `omnic.showInlineLabels` | `true` | Show the label at the end of each statement's first line. |
| `omnic.run.showIn` | `terminal` | Where program output appears: an **Omnic** terminal tab, or the Omnic output panel (`output`). |
| `omnic.run.permissive` | `false` | Experimental. Guess uncertain languages and warn instead of stopping. |
| `omnic.run.timeoutSeconds` | `30` | Time limit for each block. `0` means no limit, for a block that runs a server and never returns. |
| `omnic.run.extraArguments` | `[]` | Extra arguments for `omnic run`. |

## What runs, and when

- Opening or editing a file only **inspects** it. Inspection parses the text,
  never executes it, and always runs offline: no classifier is contacted.
- Code runs only when you use **Run Program**.
- Programs run with your own permissions. Omnic is **not a security sandbox**.
  In an untrusted workspace the Run command is disabled.

## Limits

- Highlighting outside headers is approximate, because a grammar cannot know
  which language a headerless line is. The label and margin bar show the
  language Omnic actually chose.
- Language detection is experimental. When Omnic cannot decide, it asks you to
  add a tag or header rather than guessing.
- Requires VS Code 1.90 or newer. Windows is the tested platform.

## Licence

MIT. See the LICENSE file included with the extension.
