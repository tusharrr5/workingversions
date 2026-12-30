# WorkingVersions

Which versions of AI libraries really work together? An agent installs them, runs them, and publishes the answer.

**[Check your versions](https://tusharrr5.github.io/workingversions/)** · [Library pairs](https://tusharrr5.github.io/workingversions/pairs/) · [Errors with a tested fix](https://tusharrr5.github.io/workingversions/errors/) · [Working sets](https://tusharrr5.github.io/workingversions/recipes/)

pip only checks what packages say about each other. That is often wrong, so versions can install cleanly and still
crash on the first import. This project installs sets of AI libraries on a clean Linux machine every night, makes
them do real work, and records what happens. When a set fails, an agent searches for the release that caused it, and
proves every fix in a second clean install.

## Use it

Check a requirements file, a lock file, or whatever is installed in the current project:

```bash
uvx --from git+https://github.com/tusharrr5/workingversions workingversions check requirements.txt
```

Find the fix for an error, also for "No matching distribution found":

```bash
python app.py 2>&1 | uvx --from git+https://github.com/tusharrr5/workingversions workingversions explain -
```

Stop bad upgrades in GitHub Actions:

```yaml
- uses: actions/checkout@v7
- uses: tusharrr5/workingversions@main
  with:
    file: requirements.txt
```

Give your coding agent tested versions (MCP):

```bash
claude mcp add workingversions -- uvx --from "workingversions[mcp] @ git+https://github.com/tusharrr5/workingversions" workingversions mcp
```

There is also a [free JSON API](https://tusharrr5.github.io/workingversions/tools/#api). Your version list never leaves
your machine: the tools download the results and compare them locally. For a line such as `torch>=2.4`, they ask uv what
an install would pick today and check that. Nothing gets built or installed.

## How it works

1. **Plan.** Popular versions are chosen from public PyPI download counts, together with the newest releases.
2. **Test.** Each set gets an empty environment. A short program builds a tiny model, trains a step, stores vectors or
   talks to a fake OpenAI server. A failure has to happen twice.
3. **Repair.** The agent goes back in time to a set that works, compares it with the failing one, asks a small open
   model which packages look guilty, narrows them down by halves, and searches the releases for the exact one that broke it.
4. **Prove.** A fix is published only after it passes in a new environment. The model decides the order of the tests,
   never the answer.
5. **Publish.** Results are plain JSON in [`data/`](data), and the website is built from them.

It all runs on free GitHub Actions and GitHub Pages. There is no server, no database and no paid model.
[docs/design.md](docs/design.md) explains the decisions.

## How right is it?

`uv run python evals/installer.py 6000` makes random version lists and compares every answer with the real installer.
On 30 December 2026, with 5,449 different lists:

| The checker said | Right | Wrong |
|---|---|---|
| Will not install | 2,086 | 0 |
| No clash | 3,042 | 4 |

The 4 misses were clashes hidden two packages deep. The other 317 lists got no clear answer, mostly because we do not
test those libraries with each other.

## What it does not cover

Tests run on Linux x86-64 with Python 3.12 and the CPU build of PyTorch. Problems that need a GPU, Windows or a Mac to
show up are not covered yet.

## Help

- Ask for a set that is missing: [open a test request](https://github.com/tusharrr5/workingversions/issues/new?template=test-request.yml).
  The agent tests it and replies.
- Add a library: add it to [`catalog.json`](src/compatlab/catalog.json) with a short program in
  [`probes.py`](src/compatlab/probes.py).
- Run the tests: `uv run pytest` and `npm test --prefix site`.

The code is under [Apache 2.0](LICENSE). The results in `data/` are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
