# Quickstart

This takes about ten minutes on Windows. You will install Omnic, run a
program that mixes Python and JavaScript, and see what happens when Omnic
cannot tell which language a line is in.

## 1. Check what you have

Open PowerShell and run:

```powershell
python --version
node --version
```

You need Python 3.10 or newer and Node.js 20 or newer. If `node` is not found,
install Node.js from <https://nodejs.org> and open a new PowerShell window.
gcc is optional; it is needed only for `[c]` blocks. Without it, the C line
in step 2 says `[missing]` and everything else still works.

## 2. Install Omnic

From the folder that holds the wheel file:

```powershell
python -m pip install omnic-0.8.0-py3-none-any.whl
omnic doctor
```

Expected:

```text
Omnic 0.8.0 on Windows 11

  [ok]      Python 3.x.x  (...python.exe)
  [ok]      JavaScript 2x.x.x  (...node.exe)
  [ok]      C 1x.x.x  (...gcc.exe)

All supported runtimes are available.
```

If PowerShell says `omnic` is not recognised, use `python -m omnic` in its
place everywhere below. It is the same program.

## 3. Write a program with headers

Create a file named `first.poly`:

```text
[python]
shared["words"] = "the quick brown fox".split()
print("Python made", len(shared["words"]), "words")

[javascript]
shared.longest = shared.words.reduce((a, b) => (b.length > a.length ? b : a));
console.log("JavaScript found the longest:", shared.longest);

[python]
print("Python reads it back:", shared["longest"].upper())
```

Run it:

```powershell
omnic run first.poly
```

Expected:

```text
[python] Python made 4 words
[javascript] JavaScript found the longest: quick
[python] Python reads it back: QUICK
```

Each `[python]` or `[javascript]` line starts a block. Blocks run from top to
bottom. `shared` carries data from one block to the next.

## 4. Look before you run

`inspect` shows what Omnic would do, without running anything:

```powershell
omnic inspect first.poly
```

It lists each block, its language, and why.

## 5. Leave the headers out

Create `second.poly` with no headers:

```text
import math
radius = 3
shared["area"] = round(math.pi * radius ** 2, 2)

const label = `Area is ${shared.area}`;
console.log(label);
```

```powershell
omnic inspect second.poly
omnic run second.poly
```

Inspection shows how each line was decided: `import math` is only valid
Python, `radius = 3` is Python because the next Python line uses `radius`, and
`const label` is only valid JavaScript. The run prints:

```text
[javascript] Area is 28.27
```

## 6. See Omnic refuse to guess

Create `third.poly`:

```text
shared["count"] = 7 // 2
print(shared["count"])
```

```powershell
omnic run third.poly
```

Line 1 is valid in both languages and means different things: `7 // 2` is 3 in
Python, while in JavaScript `//` starts a comment and the value is 7. Omnic
stops, explains, and runs nothing. Tell it what you meant by adding a tag:

```text
shared["count"] = 7 // 2  # py
print(shared["count"])
```

Now `omnic run third.poly` prints `[python] 3`.

## 7. Try the editor

Install the Omnic Studio extension from its `.vsix` file: in VS Code open the
Extensions view, choose **…** then **Install from VSIX…**, and pick
`omnic-studio-0.8.0.vsix`. The extension brings its own copy of the runner, so
it works even if you skipped step 2.

Open one of your `.poly` files. You will see a label on each statement and
problems underlined before you run. Press the ▶ **Omnic: Run Program** button
at the top right of the editor, or `Ctrl+Alt+R`; the output appears in an
**Omnic** terminal tab, where `Ctrl+C` stops a run.

## Next

- [User guide](USER_GUIDE.md) for the full rules.
- [Troubleshooting](TROUBLESHOOTING.md) when a message is unclear.
- Remember: Omnic runs programs with your permissions and is not a sandbox.
