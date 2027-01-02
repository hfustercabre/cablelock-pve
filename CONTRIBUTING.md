# Contributing to CableLock PVE

Thanks for wanting to help. This page is all you need to read first.

## Report a problem or an idea

[Open an issue](https://github.com/hfustercabre/cablelock-pve/issues/new/choose) and fill in its form. A security problem goes privately instead, as [SECURITY.md](SECURITY.md) says.

## How the branches work

```
your branch  →  dev  →  stg  →  main
```

| Branch | What it holds |
|---|---|
| `dev` | The work in progress. **Your pull request goes here.** |
| `stg` | What the next release will be, with every test run on it. |
| `main` | The latest release. |

Nothing skips a step, and only the maintainer moves these three.

## Name your branch

`<type>/<what-it-is>`, in lowercase words joined by hyphens:

| Type | For | Example |
|---|---|---|
| `feature/` | something new, or a change to how something works | `feature/dark-mode` |
| `fix/` | a bug | `fix/crash-on-start` |
| `chore/` | anything users won't notice: docs, tests, tooling | `chore/update-readme` |

`release/` and `hotfix/` are the maintainer's.

## Propose a change

1. For something big, open an issue first, so that no work is lost.
2. Fork the repository and make your branch from `dev`.
3. Make the change, one thing per pull request, and check it: `tests/lint.sh` reads the scripts and the Python files (it needs shellcheck and Python 3), and `tests/run.sh` tries everything in containers of Debian 13, with pretend cables (it needs Docker). The containers are privileged: run them on your own computer, not on a server.
4. Open a pull request into `dev` and fill in its template.

Every pull request is reviewed before it's merged, and it reaches everyone with the next release. By opening one you agree to license your contribution as the project is ([LICENSE](LICENSE)).
