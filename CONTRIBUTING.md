# Contributing

Issues in French or English are welcome. This repository is public: never post personal data, keys or tokens, and do not post a whole `.marcel/` folder, which describes your project.

## How work is tracked

- **Issues** hold the work; an `epic` issue lists the steps of a larger theme.
- **Milestones** follow the themes of the [roadmap](ROADMAP.md).
- **Labels** give the area and the priority (`P0` to `P2`):

| Label | Area | Files |
|---|---|---|
| `entretien` | interview and document templates | `skills/marcel/SKILL.md`, `templates.md` |
| `relecture` | checker and reviewer | `skills/marcel/check.py`, `agents/` |
| `salle` | control room page | `room/` |
| `moteur` | hooks, journal, server, `room` tool | `runtime/`, `hooks/`, `.mcp.json` |
| `langues` | texts in the languages Marcel speaks | |
| `ci` | Actions, tools and releases | `.github/` |

## Layout

The plugin is in `plugins/marcel`, the user guide in `docs/`. The guide's `docs/index.html` is generated from `docs/monograph.json` with the generator of [vincentlauriat.github.io](https://github.com/vincentlauriat/vincentlauriat.github.io), so edit the JSON, not the HTML:

```shell
python3 <vincentlauriat.github.io>/tools/monograph/build.py docs/monograph.json -o docs/index.html
```

## Tests

From `plugins/marcel`. Python 3.9 or later; Node is needed for development only.

```shell
python3 -m unittest discover -s tests
node --test
claude plugin validate .
```

To try your copy in Claude Code, start it with the plugin folder: `claude --plugin-dir <this repository>/plugins/marcel`.

## Rules of the plugin

- Python standard library only, plain JavaScript with no build step, nothing for the user to install.
- The control room never shows as a fact something that no hook recorded.
- The hooks stay silent and always exit 0 outside a Marcel run.
- A run uses the `room` tool and the file tools only: any other command would ask the user for one more approval.

## Making a change

1. Branch from `main` (`feat/…`, `fix/…`, `chore/…`). Nothing is pushed directly to `main`.
2. Use [Conventional Commits](https://www.conventionalcommits.org), in English.
3. Open a pull request with `Closes #<issue>`: merging it closes the issue.
4. CI must be green. Pull requests are squash-merged.

CI does not run Marcel in Claude Code. A change to the interview, the tools or the approvals also needs a real run, and the pull request says where it was done.

## Releasing

1. In the pull request, set the version in `plugins/marcel/.claude-plugin/plugin.json` and add its section to `CHANGELOG.md`.
2. After the merge, tag `main` with `v<version>` and push the tag. The *Release* workflow checks the version, runs the tests and publishes the release with the changelog section.

The [toolkit](https://github.com/vincentlauriat/toolkit) marketplace installs Marcel from `main`: users can get a change as soon as it is merged, so merge only what is ready to be used.
