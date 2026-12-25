# Strategy: from cross-language checks to trustworthy interoperability

Omnic began with the goal of running blocks of different programming languages
as one program. The first practical milestone is more focused: compare two
implementations of the same behavior, discover what differs, and produce
reproducible evidence.

## Current focus

The verifier runs trusted Python and JavaScript/TypeScript implementations in
their real runtimes, observes values and exceptions, and compares the results
under an explicit contract. It preserves input cases and reports differences or
incomplete observations. See [the verifier guide](VERIFY.md) and the
[semantic catalogue](semantics/README.md) for concrete comparisons and examples.

A Python backend and a JavaScript frontend can duplicate pricing, validation,
parsing, or formatting. The copies may drift as code evolves. Running both
implementations against the same cases helps expose disagreements without
requiring a developer to rewrite either implementation.

Comparing observed results cannot prove equivalence for untested inputs.
TypeScript support depends on the Node runtime and compilation setup.
A missing or unobservable value must not be treated as a demonstrated match.
The tool runs code with the user's permissions and is not a security sandbox.

## Evidence and next steps

1. Improve correctness, reproducibility, and the report and replay workflow on
   the currently supported Python/JavaScript/TypeScript verifier pair.
2. Test developer onboarding and the time spent creating and changing real
   comparison cases. Compare against existing testing approaches under the
   same conditions, and publish results with their limitations rather than
   claiming an unmeasured speed advantage.
3. Add language support only after designing and testing appropriate runtime
   adapters. Broader mixed-language programming remains a long-term goal, not
   a feature or guarantee of the current release.

The public detection evaluation is documented in
[evaluation/README.md](../evaluation/README.md). The source preview excludes
private, sealed benchmark material so future blind evaluations remain useful.
No general performance win or formal equivalence claim is made.
