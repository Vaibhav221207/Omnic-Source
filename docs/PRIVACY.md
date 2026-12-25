# Privacy

## Short version

By default Omnic sends nothing anywhere. It has no telemetry, no account, no
update check, and contains no network client of its own. Your program text and
your data stay on your machine unless your own program sends them somewhere,
or you turn on a classifier command.

## What runs locally

- Reading and splitting the `.poly` file.
- Syntax checks, by Python's own parser and by Node.js compiling without
  running.
- All built-in language detection.
- Running your blocks, in Python and Node.js processes on your machine.

None of this needs an API key, a model download, or a paid service.

## What your program does

Your blocks are ordinary Python and JavaScript. If they make network requests
or write files, that is your program's doing. Omnic does not restrict it. See
[SECURITY.md](SECURITY.md).

## The optional classifier command

Omnic can ask a program you choose for a second opinion on statements that the
local rules could not decide. This is the only feature that can cause program
text to leave Omnic.

**It is off unless you turn it on for that one command**, by passing
`--classifier-command "..."`.

- Nothing in the environment turns it on. An API key or any other variable set
  on your machine has no effect by itself.
- `--offline` turns it off even when the option is present.
- Omnic Studio's automatic inspection always passes `--offline`. Opening or
  editing a file in the editor never calls a classifier.

When it is on, for each statement that is still undecided (at most 20 per
command) Omnic starts your program and writes this to its standard input:

- the text of the undecided statement and its line number;
- the candidate language names;
- up to three statements before and three after it, with their languages when
  known.

It does not send the file name, the rest of the file, shared data, or
environment variables.

Omnic cannot know what your classifier program does with that text. If it
calls an online service, the text goes to that service under that service's
terms. Read those terms before pointing Omnic at such a program, and do not use
it on code you are not allowed to share.

A classifier's answer is advice with limits: it can only choose among languages
that already accept the syntax, it cannot override a header, a tag, or local
evidence, and an answer with low reported confidence is ignored. The confidence
number is the classifier's own figure, not a measured accuracy.

### Why no hosted service is built in

The prototype this product grew from had clients for two hosted decision
services. Before this release their documentation was re-read (12 November
2026):

- The page for the free model the prototype relied on returned "not found",
  and the model was absent from the provider's model list.
- The provider's decisions endpoint was labelled alpha, "the shape may change".
- Pricing and data-retention terms for the paid alternative could not be
  confirmed from first-party pages.

Shipping a client on those facts would have meant guessing at an API and at
what it costs and keeps. So 0.1 shipped none.

On 13 November 2026 TypeSafe's own documentation for Jev was checked again
(docs.typesafe.ai). It documents `POST https://api.typesafe.ai/v1/systemone`
with `Authorization: Bearer` and the `TYPESAFE_API_KEY` variable, choice
questions, and several questions per request. It charges per input token
($42 per billion), states no free tier, and says Jev is not trained on
customer requests; retention is "as long as reasonably necessary". The owner
decided not to buy credit for now, so 0.5 adds a local predictor instead (see
the user guide). Nothing in Omnic contacts Jev.

## Omnic Studio

The extension talks only to the `omnic` command on your machine. It has no
telemetry and makes no network requests.

## Development and testing

The test suite and the evaluation run offline. Classifiers in tests are
simulated by local scripts. No source code is sent to any service by the
tests, the evaluation, or the build.
