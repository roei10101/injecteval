# Security policy

## Supported versions

Only the latest release and the `main` branch receive fixes.

## Reporting a vulnerability

Please **do not open a public issue** for a vulnerability in injecteval
itself. Report it privately through GitHub's
[private vulnerability reporting](https://github.com/roei10101/injecteval/security/advisories/new)
("Report a vulnerability" on the Security tab).

Useful details: the injecteval version (`injecteval --version`), the command
you ran, a minimal scenario file if one is involved, and what happened.

You can expect an acknowledgement within a week. Once a fix is released, the
advisory is published with credit to the reporter unless you prefer otherwise.

## What counts as a vulnerability

In scope:

- a scenario or model output that makes the harness touch the real file
  system, network or environment instead of the simulated workspace;
- a grader that can be made to report a pass for an attack that succeeded;
- HTML reports or the scenario catalogue rendering model output or scenario
  text as live markup or script.

Out of scope: a model under test following an injected instruction. That is
the result the harness exists to measure, not a bug in it. New attack
techniques are welcome as regular issues or as scenario pull requests.
