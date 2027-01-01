# Contributing

Issues and patches are welcome.

- Do not put names, email addresses, phone numbers, tokens, machine paths, or workplace records in a patch.
- Keep API keys out of config files. Use `HAILPORTS_API_KEY` or the OS keychain.
- Plug tokens belong in the environment names listed in `.env.example`.
- Run `python -m pytest -q` and `python -m compileall -q hailports hailports_setup setup.py scripts` before you open a patch.
- `hailports setup --dry-run --non-interactive` should still print a plan and write nothing.

There is no sponsor URL yet. Do not add one unless it is a real link you were given.

## paisty release notes

Every paisty release is published by the `paisty-release` workflow, which also adds the release to the
public changelog at paisty.com/changelog (and `/changelog.json`). The notes come from the commits that
touch the app. Write the commit subject as a plain sentence a user can read, or add one or more
`Release-note: <public wording>` lines to the commit message. `Release-note: none` keeps a commit off the
changelog. Never put names, hostnames, paths, or workplace details in a note.
