# Design

## What this is

An agent that installs AI libraries together, runs them, and publishes which versions really work. pip and uv only
check the version ranges that packages declare. Those ranges are often too wide, so a set can install and still fail.

It is for developers who use Python AI libraries, and for the coding agents that write their requirements.

## Goals

- Answer three questions: Do these versions work together? What does this error mean? Which versions should I use?
- Never publish a guess. Every answer has a run behind it.
- Cost nothing to run: no server, no database, no paid model.
- Be useful outside the website, through JSON, a command line tool, an MCP server and a GitHub Action.

## Not goals

- GPU-only behaviour. Tests use the CPU build of PyTorch on Linux x86-64, and every page says so.
- Security scanning and licence checks.
- Testing the user's own code.

## How a set is judged

| Result | Meaning |
| --- | --- |
| `works` | It installs and the test program finishes |
| `fixable` | It installs and fails, and holding back other packages makes it pass |
| `breaks` | It installs and fails, and the agent found nothing around it that helps |
| `conflict` | The installer refuses the set |
| `unknown` | It could not be tested fairly |

Five rules keep wrong answers out:

1. A failure has to happen twice in fresh environments.
2. `breaks` is only published when both versions pass the same test in some other set. Otherwise the pair is not to
   blame, and the result is `unknown`.
3. Network errors, full disks and timeouts never count against a version.
4. A fix is published only after it passes in a fresh environment.
5. A release is only named when it was run and failed, and the version before it was run and passed. It is shown with
   the error it gave itself, which is not always the error of the whole set.

## The repair agent

1. **Remember.** Try fixes that worked for the same error before.
2. **Add what is missing.** Some packages forget to declare what they import, such as `six` or `setuptools`. Only names
   from a short list in the code are ever installed, never a name taken from an error message.
3. **Go back in time.** Resolve the other packages as they were on the day the pinned versions came out. If that set
   passes, something released later is to blame.
4. **Rank the suspects.** Compare both sets. A small open model (Qwen3.5 4B, run by llama.cpp inside the test job) reads
   the error and orders the packages that changed. Fixed rules order them too, and both orders are stored, so the model
   can be measured against the rules.
5. **Find the smallest group.** Put packages back in halves until only the ones that matter are left.
6. **Find the release.** For each package in the group, hold the others back and search its releases for the first one
   that fails. Versions that cannot be installed are skipped and never blamed.
7. **Prove it.** Run the fix in a new environment.
8. **Blame a pin.** If nothing around the two versions helps, swap one of them for an older release and search again,
   the newer one first. The answer is then which release to stay below.

A search stops after 80 runs. What it has not proven by then is not published.

The agent is tested in hundreds of random pretend worlds (`tests/test_agent_worlds.py`), where packages break, refuse
each other and forget to ask for what they need. Every fix and every release it names has to be true in all of them.

Every release says in its own metadata which versions of other packages it accepts. `needs.py` reads that from PyPI for
all releases of all libraries, once per release, and the checker uses it before anything else: a set that a package
itself forbids is "Will not install", and a test that stopped at the rule of one release says nothing about another.
The same goes for a third package that both use: langchain 0.3 and langchain-openai 1.0 want different releases of
langchain-core, so no installer takes the two. If we have no tested set to offer instead, the checker names the newest
release that the rules allow, and says that nobody ran it.

A list without exact versions, or a question such as "which torch works with transformers 4.44.2", has nothing to check.
There the website looks for the newest versions where every pair in the list passed. If one of our working sets has all
of them, that set is the answer. Libraries that we never test with each other can still get in each other's way, so
`data/asks.json` holds all that every tested release asks for, and two releases that cannot meet are never offered.
The website and the command also use it for lists with exact versions: langchain 1.7.1 with langgraph 1.0.10 is "Will
not install", although that pair has no tests of its own.

A release also has files only for some Python versions and systems. `pythons.py` reads the names of those files from
PyPI for every release, so that "No matching distribution found" gets an answer too: which Python to use, or which
release this Python can take. The versions that pip lists in its message often show which Python it ran on. For the
newest release of every library, `uv` also looks for files of everything that it needs, on six Python versions and three
systems (`data/newest.json`). That only reads metadata: nothing is installed.

For a version that lies between two tested ones, the checker says what the sets on all sides do, and only when they
agree. How often such a guess is right is measured on every build, by hiding each tested version once, and shown on the
website.

The model never decides an answer. It only decides which test runs first, so a bad guess costs time and nothing else.

## How right the answers are

`evals/installer.py` compares random version lists with uv, and the README has the latest numbers. A wrong "Will not
install" is the worst mistake, because it sends people away from versions that are fine, so there must be none. A
missed clash is a known gap: we read what two libraries ask for directly, not what their own packages ask for.

## Parts

| Part | Job |
| --- | --- |
| `src/compatlab/catalog.json` | The libraries, pairs and working sets to test |
| `src/compatlab/probes.py` | The small programs that put libraries to work |
| `src/compatlab/lab.py` | Chooses versions, builds environments and runs the programs |
| `src/compatlab/agent.py` | The repair agent |
| `src/compatlab/results.py` | Plans each night and publishes results |
| `src/compatlab/trust.py` | Checks what the test jobs send before it is published |
| `src/compatlab/needs.py` | What each release asks for from the other library of a pair |
| `src/compatlab/pythons.py` | Which Python versions and systems each release has files for |
| `src/compatlab/check.py`, `mcp_server.py` | What users run |
| `data/` | The published results |
| `site/` | The website, built from `data/` |
| `.github/workflows/` | The nightly run, test requests, the website and the project's own tests |
| `.github/rename.py` | Changes the project's name and address everywhere |

## Approaches considered

- **Read package metadata only.** Fast and complete, but it repeats the claims that turn out to be wrong.
- **Ask a language model.** Cheap, but it gives stale or invented versions with full confidence.
- **Run everything.** Slower and limited to popular versions, but the answers are true. This is the one we chose.

## Security

Test jobs run packages from strangers. They have read-only access, no secrets and a clean environment, and they cannot
publish. A separate job that never runs those packages commits the results. It reads each one like a form filled in by a
stranger (`src/compatlab/trust.py`): a fix may only name packages from the tested set, lists may only hold exact
versions, and the fix has to match the set that passed. Requests from issues are read by a parser that only accepts
library names from the catalog and versions that exist on PyPI.
