# AGENTS.md

Rules an AI agent (or a new contributor) follows in this repository.

## What this is

`apx-aws`, an Action Platform plugin package: the `aws/lambda` and `aws/amplify` deploy targets, the `aws-ssm` and `aws-secrets-manager` secrets backends and the `aws-rds` database provider, one package with five plugins. `apx_aws.shared` knows no service and the services do not know each other (`import-linter` enforces it).

## Commits

[Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/): `type(scope)!: description`, in English, imperative, lowercase, no period.

| Type       | When                       | SemVer |
| ---------- | -------------------------- | ------ |
| `feat`     | new feature                | minor  |
| `fix`      | bug fix                    | patch  |
| `docs`     | documentation only         | —      |
| `style`    | formatting, no code change | —      |
| `refactor` | neither fix nor feature    | —      |
| `perf`     | performance                | patch  |
| `test`     | tests                      | —      |
| `build`    | build system, dependencies | —      |
| `ci`       | CI config and scripts      | —      |
| `chore`    | maintenance, releases      | —      |
| `revert`   | reverts a commit           | —      |

`!` after the type/scope, or a `BREAKING CHANGE:` footer, marks a major bump. One commit per concern; stage files explicitly — never `git add .`. CI enforces the format on every pull request (`conventional-commit` workflow).


## No AI references

Never mention AI or AI tools in commit messages, pull request or issue text, code, comments, documentation, templates or skills: no Claude, Claude Code, Codex, Gemini, ChatGPT, Copilot, no `Co-Authored-By` trailer for an AI, no "Generated with", no "AI-assisted" badge. CI fails a pull request whose commits break this rule.


## Branches

Git-flow, enforced by git hooks locally (`action-platform install` once per clone) and by CI on pull requests:

- Work on `<kind>/<code>[-slug]` — `action-platform branch feature 42 login`. Kinds: `feature bugfix hotfix release support chore docs refactor test ci perf`.
- Never commit on `main`, `master` or `develop`; the release tool is the only thing that does.
- `feature`/`bugfix`/… merge into `develop` (or the default branch when there is no `develop`); `release`/`hotfix` into `main` and `develop`.


## Enforced on the code host

With `[gitflow.protection] enforce = true` in the app settings, the platform protects `main`, `master` and `develop` on GitHub, GitLab or Bitbucket: no direct push, no force push, no deletion. Changes merge only through a pull request whose `gitflow` and `conventional-commit` checks, and the project's CI, pass. Only the platform's own identity pushes `chore(release)` commits; nobody else bypasses this, owners included.


## Checks before a PR

```bash
ruff check . && ruff format --check .
lint-imports
pytest -q
```

## Release

The platform cuts the tag and the release (`releases_create`); that never publishes. Publishing is a deploy of the `pypi` scope (`deployments_create`), which dispatches the `Package PyPI` workflow on the release tag. `LAST_VERSION` and `CHANGELOG.md` are written by the release, never by hand.
