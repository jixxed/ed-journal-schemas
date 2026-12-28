# Contributing

This repo consists essentially of two parts, the schemas (located under `schemas` and the docs (everything else)).

## Schemas

Found a bug in the schema? Want to add better descriptions? Want to add new schemas after a game update? Then `schemas` is the right place.

Schemas **must** be named `schemas/$nameOfSchema/$nameOfSchema.json`, where `$nameOfSchema` is identical to the `event` value from the JSONL Entry found in the Journal.

Note that every schema **must** have `extends` and `allOf` defined for the `_Event.json` partial due to historic and Java-codegen reasons. This partial also defines the `timestamp` and `event` keys, which you **must** omit when defining a schema.

## Docs

To work on docs, you should have a system with `make`, `python3` and `uv`.

Start by running `make install` to get the needed dependencies set up. This will also create a `.venv` directory, containing your virtual environment. From here, run `make generate` to generate all gitignored files and Document Stubs.

**NOTE**: You only need to do this if you want to make changes outside of adding a schema. The Doc pages are automatically updated to extract the relevant info from the Schema Files.

Your changes should happen to files located under `docs`. Each Schema gets a file generated for it. If that file has **additional text**, it is retained, and should be committed.

To start up a dev server, run `make dev`.

**NOTE**: `make build` (and therefore `make ci`) post-processes the generated search index with `scripts/enrich_search_index.py`, which is **part of the build**: it must be committed together with the `Makefile` change that calls it, otherwise `make ci` fails on a fresh checkout. What it delivers is better odds, not a guarantee — searching for a word from the middle of a joined event name is a ranking outcome, so the page can still be pushed off the first result page by other matches. Measured on the current index (278 event pages, whether the page appears on the first result page): searching the last word of the name finds it for 137 pages before and 256 after; a word from the middle of the name finds it for 32 before and 66 after; searching the joined name itself (`buyammo`) and the exact name (`BuyAmmo`) stays at 278 before and after.

The dev-server writes its own search index and has no hook for that step, so on `make dev` those partial-word searches will not find the pages. To get production-like search locally, run `make enrich` in a second terminal, and run it again after each edit (the dev-server overwrites the index whenever something changes).

After you have made your changes, run `make pre-commit`. This will remove any of the unmodified stub files again, followed by a spell-checking run.

**TIP**: using `make install-git-hook` you can install a git precommit hook, which will run `make pre-commit` for you whenever you do a git commit. Can be removed again with `make uninstall-git-hook`.

Try to place improvements to description and examples into the Schema. Only opt to contributing the the docs if you are contributing full examples / longer explanations, which would not be sensible within JSON Schema.