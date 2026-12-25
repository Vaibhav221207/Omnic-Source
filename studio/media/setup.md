# Setting up Omnic Studio

Omnic Studio comes with its own copy of the Omnic runner. You only need the
language runtimes.

## 1. Python 3.10 or newer

Omnic itself runs on Python, and so do your Python blocks. If `py --version`
or `python --version` in a terminal prints 3.10 or newer, you are done.
Otherwise install Python from <https://www.python.org> and restart VS Code.

## 2. Node.js 20 or newer, for JavaScript blocks

Install it from <https://nodejs.org>, then restart VS Code so it sees the new
PATH.

## 3. gcc, for C blocks (optional)

Only needed if your files have `[c]` blocks. On Windows, install MinGW-w64 and
check that `gcc --version` works in a new terminal.

## 4. Check

Run **Omnic: Check Runtimes** from the Command Palette (`Ctrl+Shift+P`). The
Omnic output panel lists each language, the version found, and what to do
about anything that is missing.

## 5. Run

Open a `.poly` file and press the **▶ Omnic: Run Program** button at the top
right of the editor, or `Ctrl+Alt+R`. Output appears in an **Omnic** terminal
tab; press `Ctrl+C` there to stop a run.

If you also have the Code Runner extension, its ▶ button appears there too.
Code Runner does not know `.poly` files; use Omnic's (hover to see its name).

## Optional settings

- **Omnic: Python** (`omnic.python`): the `python.exe` that runs Omnic and your
  Python blocks. Set it to a virtual environment's Python when your program
  needs packages installed there, for example
  `C:/projects/venv/Scripts/python.exe`.
- **Omnic: Command** (`omnic.command`): only if you installed Omnic yourself
  with pip and want the editor to use that copy instead, for example
  `C:/tools/omnic-venv/Scripts/python.exe -m omnic`.

## What runs, and when

- Opening or editing a `.poly` file only **inspects** it. Inspection parses
  the text and never executes it, and it never contacts a classifier.
- Your code runs only when you choose **Omnic: Run Program**.
- Programs run with your own permissions. Omnic is not a security sandbox, so
  only run `.poly` files you trust. In an untrusted workspace the Run command
  is disabled.
