# Contributing

Thanks for helping. Issues and pull requests are welcome in English or German.

## Setup

1. Install Blender 4.2 or newer (5.2 or newer is recommended for the game-asset pipeline).
2. Clone the repository, then install it in editable mode: `pip install -e .`
3. Point VibeBlend at Blender: set `VIBEBLEND_BLENDER` to the Blender executable, or `VIBEBLEND_PYTHON` to a Python with `bpy`.
4. Check the setup with `vibeblend doctor`.

Some host-side tests need `numpy`. The Godot script lint needs `gdtoolkit`. Both are optional; the tests that need them are skipped otherwise.

## Tests

```bash
python tools/run_tests.py -j 3              # whole suite, one process per test class, longest first
python tools/run_tests.py --failed          # only the classes that failed last time
python -m unittest tests.test_e2e -v        # a single module
```

There is no CI, so run the tests that cover your change before you open a pull request, and say in the pull request which ones you ran.

Engine live tests (`tests.test_engines_live`) run only with `VIBEBLEND_UE` and `VIBEBLEND_GODOT` set. Runs that need a GPU, an engine or the Blender window are listed in [docs/auf-dem-pc.md](docs/auf-dem-pc.md).

## Conventions

- **No dependencies.** Use only the Python standard library and Blender. Optional tools (glTF Validator, gdtoolkit) are detected, never downloaded.
- **Small answers.** Every command answers in as few tokens as possible. A step reports in one line.
- **Docs follow the code.** A new `vb` function needs a docstring and a section in `tools/gen_docs.py`. Then regenerate the reference with `blender -b --factory-startup --python tools/gen_docs.py`. `tests/test_docs.py` checks the result.
- **Line endings** are LF (see `.gitattributes`).
- **Versions** must match across the package, add-on, manifest, plugin and marketplace. `tests/test_version.py` checks this.
- **Licence:** contributions are GPL-3.0-or-later. Code from other projects is welcome only under a GPL-3-compatible licence and with a note on where it came from.

## Pull requests

- Keep one topic per pull request.
- Describe what changed and how you tested it.
- Add an entry to `CHANGELOG.md` under the unreleased version.
