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

After you have made your changes, run `make pre-commit`. This will remove any of the unmodified stub files again, followed by a spell-checking run.

**TIP**: using `make install-git-hook` you can install a git precommit hook, which will run `make pre-commit` for you whenever you do a git commit. Can be removed again with `make uninstall-git-hook`.

Try to place improvements to description and examples into the Schema. Only opt to contributing the the docs if you are contributing full examples / longer explanations, which would not be sensible within JSON Schema.