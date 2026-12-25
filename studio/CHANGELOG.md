# Omnic Studio changelog

The extension and the `omnic` command share one version number.

## 0.8.0

- The bundled runner supports calls between Python and JavaScript, so a site
  run from the editor can answer each visitor with fresh data.

## 0.7.0

- HTML and CSS: real highlighting under `[html]` and `[css]`, and for lines
  that start with a tag anywhere else; an HTML page snippet.
- The bundled runner recognises HTML and CSS without headers.

## 0.6.0

- Programs that keep running (servers, timers) stay in the Omnic terminal
  until stopped; the terminal says so, and shows "Stopped." afterwards.
- Output from background work is shown with its language label.
- `omnic.run.timeoutSeconds` accepts 0 for no limit.

## 0.5.0

- Predicted lines are labelled "predicted from nearby code" and get a blue
  information mark; hover explains why, and `Ctrl+.` adds a tag to change it.
- New setting `omnic.predict` (on by default).
- The status bar says how many lines were predicted.

## 0.4.0

- The runner bundled in the extension includes the C improvements: nested
  records through `shared_path_*` functions, and exact lines for crashes.

## 0.3.0

- Fewer lines need a tag: plain variables and `.reverse()` calls are placed
  with the code that uses them. The runner bundled in the extension includes
  this change.

## 0.2.0

- Runs show in an **Omnic** terminal tab by default, with each line's language
  label in colour and errors in red. `Ctrl+C` in the tab stops the run. The new
  setting `omnic.run.showIn` switches back to the output panel.
- C support: highlighting under `[c]`, a `[c]` snippet, and the bundled runner
  includes the C adapter. C needs gcc.
- Statements with the same effect in every language show "same in every
  language" instead of asking for a tag.
- The status bar warns about a missing runtime only when the file needs it.

## 0.1.0

First release candidate.

- `.poly` language support: header-aware syntax highlighting, snippets,
  bracket and indentation rules.
- Automatic inspection on open, edit, and save through `omnic inspect`.
  Inspection never executes code and always runs offline.
- Language markers and labels for every statement; hover explanations.
- Diagnostics for undecided statements, syntax errors, unknown headers, and
  missing runtimes, with quick fixes that add a tag or header.
- Run and stop commands, with a ▶ button in the editor title bar,
  language-labelled output, and original-line errors.
- The Omnic runner is bundled in the extension, so it works with only Python
  and Node.js installed. `omnic.python` picks the Python; `omnic.command`
  can point at a separately installed runner instead.
- Runtime check and bundled setup guide.
- Running is disabled in untrusted workspaces.
