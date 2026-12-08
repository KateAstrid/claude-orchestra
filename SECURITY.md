# Security policy

## Reporting a vulnerability

Please report security problems privately: open the **Security** tab of this repository and choose
**Report a vulnerability**. Do not describe the problem in a public issue or pull request.

Do not open a public issue or pull request with the details of a vulnerability. Include the plugin version (`.claude-plugin/plugin.json`),
the steps to reproduce, and the impact you see. Do not include real secrets or tokens in the report.

You can expect an acknowledgement within a few days. A fix is released as a new plugin version and noted in `CHANGELOG.md`.

## Scope

In scope: the hooks (`hooks/`), the scripts (`scripts/`), and the install flow, for example a guard that can be bypassed
or a hook that leaks a secret into its output.

Out of scope: the behavior of Claude Code itself, and projects that use this plugin.

## Supported versions

Only the latest released version receives fixes.
