# Security limits

## Omnic is not a sandbox

Running a `.poly` file is exactly as powerful as running a Python script and a
Node.js script yourself. The blocks run with **your** permissions. They can:

- read, change, and delete any file you can;
- use the network;
- start other programs;
- read your environment variables, including any secrets stored there.

C blocks are compiled with your gcc and run as ordinary programs with the same
permissions. Checking a C block before a run asks gcc to read and check the
source; it builds and runs nothing.

Omnic runs each language in a separate process. That separation exists so the
runtimes can coexist, not to contain them. It protects nothing.

**Only run `.poly` files you trust**, the same way you treat any script. If you
need to run code you do not trust, use a real isolation tool such as a
disposable virtual machine or container, and run Omnic inside it.

## What inspection does and does not do

`omnic inspect` never executes your program. It asks each language's parser
whether text is valid: Python's `ast.parse`, and Node.js constructing a
`vm.Script`, which compiles without running. The test suite checks that
inspecting a file with side effects causes none.

Inspection does start the Python and Node.js programs installed on your
machine. If those programs themselves have been tampered with, inspection is
not safe either. That is outside what Omnic can check.

## Omnic Studio

- Opening or editing a file only inspects it.
- Code runs only through the **Run Program** command.
- In a VS Code workspace you have not trusted, the Run command is disabled, and
  the settings that choose which command to start (`omnic.command`,
  `omnic.run.extraArguments`) cannot be overridden by the workspace.

## The classifier command

`--classifier-command` runs a program you name, with your permissions. Omnic
starts it directly, without a shell. Name only programs you trust. What that
program does with the text it receives is described in [PRIVACY.md](PRIVACY.md).

## What Omnic does guard

These are correctness guards, not security boundaries:

- **Shared data is validated twice**, once in the worker and again in the
  coordinator, before it reaches the next block. Unsupported types, unsafe
  numbers, excessive nesting, and oversized data are refused. Arguments and
  results of calls on the direct channel (next point) are the exception: they
  are checked once, by the program that sends them.
- **The direct call channel** (Windows only) is a named pipe on this computer
  through which Python and JavaScript pass calls to each other. Omnic opens no
  network port for it. The pipe's name and a secret are new for every run, and
  a caller without the secret is turned away. Like the token below, this
  prevents accidents and is not a defence against hostile code.
- **Live handles** are numbers that point into a table of the owning
  program. Using one runs the object's code in the owner, with the same trust
  as any block. Objects stay in the table until the run ends.
- **Worker replies are validated** before use: malformed JSON, duplicate keys,
  missing fields, and wrong types stop the run with a clear message.
- **Protocol lines carry a random per-run token**, so ordinary output that
  reaches the worker's output pipe is passed through as output and cannot be
  mistaken for a reply. This prevents accidents. It is not a defence against
  hostile code, which runs in the same process as the worker and can read the
  token.
- **Time limits** stop a block that runs too long.
- **Cleanup**: Omnic's own workers are stopped on success, failure, timeout,
  interruption, and, on Windows, when the Omnic process itself is killed.
  Programs started by your code are not tracked or stopped.

## Resource use

There are no memory, CPU, or disk limits beyond the per-block time limit.

## Reporting a problem

No public issue tracker exists yet because nothing has been published. Until
the owner sets one up, report problems to whoever gave you this software.
