# Enterprise integration

This package is a self-contained harness for Amazon US apparel product
attribute structuring. A harness is the unit an enterprise deploys: the skill
instructions and Agent Skills layout, the MCP capability map, the canonical
knowledge datasets, the deterministic scripts, the JSON Schema contracts, and
this harness's own golden cases. It is a manifest, not a service: the runtime
owns the loop, model choice, retries, budgets, and review UI, and loads the
parts below by path.

The package is immutable. Never edit a packaged file in place; publish a new
harness version instead.

## Enterprise consumption sequence

1. **Load the skill directory.** Register the package root in the enterprise
   skill registry so the loader reads `SKILL.md` and exposes `scripts/`,
   `references/`, and `assets/` by relative path.
2. **Read `mcp.json` and start the servers.** Resolve every `${ENV_VAR}`
   placeholder from the runtime environment, start or connect to each
   `mcpServers` entry, and run the health check recorded in
   `references/provenance.json`. An unresolved placeholder is a hard error;
   never write resolved values back into the package.
3. **Read `references/pipeline.json`.** Use its `inputs`, `target`, and
   `capabilities` map. Steps name the logical capability
   `document.extract_text`, not a concrete tool, so the runtime binds the
   capability through the map.
4. **Execute each step in order.** Invoke the declared executor (`tool`,
   `agent`, or `script`), validate its output against the step's
   `output.schema`, and enforce `on_invalid` and `review_gate` before the next
   step. `needs_review` stops the automatic path and routes to a human.
5. **Run the packaged scripts.** The deterministic commands below read the
   resolved inputs and write one step-result envelope each. Scripts exit
   non-zero on invalid input and never write partial success; treat a
   non-zero exit as a failed step.
6. **Load taxonomy, vocabulary, and rules only when a step needs them.** Keep
   progressive disclosure: `map_category` and `check_completeness` read the
   taxonomy, `normalize_units` reads the vocabulary, and `check_compliance`
   reads the rules.
7. **Persist every validated output, artifact URI, hash, and rights record
   for audit.** Store the step-result envelopes, the final product record,
   and the resolved harness version together so a reviewer can replay the
   run.
8. **Run the golden cases and compare them with the expected constraints.**
   Validate `references/examples/<case>/expected.*.json` against the step
   contracts, then compare the final record's category, missing-required
   list, compliance status, and review flag with the expected values.
9. **Use the packaged runner for a first pass.** `python scripts/run_evals.py
   --root .` performs the static check, runs the deterministic steps, replays
   the expected agent outputs, and compares every final record. Add
   `--agent-command <command>` to delegate agent and validator steps, and
   `--tool-command <command>` to delegate image or PDF extraction, to the
   enterprise runtime; a step without a matching command is replayed. The
   runner never calls a model or MCP server itself.

If the runtime cannot run stdio servers or packaged scripts, it can use the
contracts, knowledge, and rules directly and substitute its own OCR endpoint.
The pipeline shape and contracts stay the same.

## Tool subset

The harness's declared surface is the `capabilities` map in
`references/pipeline.json` plus the packaged scripts under `scripts/`. Its
effective tools are the intersection of the host policy and that declaration:
a harness can only narrow the host's tools, never broaden them. A host that
forbids write tools still runs this harness, because every step needs only
read access to inputs and knowledge plus writing its own step output. A
declared tool that the host cannot grant fails the run; the runtime must not
substitute a broader tool or silently drop a capability.

## Concurrent runs

The package is immutable and read-only at run time. Every run gets its own
workspace and output namespace keyed by a run id; no step writes to a shared
package path or to another run's directory. Knowledge datasets are namespaced
per harness, while master data (shared reference tables and catalogs) is
read-only and shared. Multiple users may run the same harness concurrently
without collisions, because nothing in the package is mutable state.

## Self-check and evals

`python scripts/check_package.py --root .` is the static self-check: it
verifies the manifest files, front matter, contracts, pipeline references,
capability references, and required files before any run. It also enforces the
packaged runner's fixed interface: a `product` input, exactly one
`document.extract_text` tool step with a `uri` input and the `ocr-text`
contract, and only the runner's mapped scripts with their exact input keys, so
a package that passes the check is runnable. The harness carries
its own golden cases under `references/examples/` and never shares an eval set
with another harness; each harness version owns its cases and expected
constraints. Record eval results per harness version so a contract or
knowledge change is traceable to the run that proved it.

`python scripts/run_evals.py --root .` is the deterministic golden-case
runner. Replay mode is offline: it validates the package, runs the text
extraction helper and every script step, replays the expected agent outputs,
validates every step-result against its contract, and compares the final
record with its expected value. It also verifies that the final `product_id`
matches `input.json` and that every evidence quote is an exact substring of
the extracted text or a table row, contains its attribute's `raw` text, and
cites the extraction's source name. The run
is live when either command is supplied: `--agent-command` delegates agent
and validator steps, and `--tool-command` delegates non-text tool steps;
steps without a matching command are replayed. Each command receives one JSON
request on stdin (with `root`, `case`, `step`, resolved `input`, and
`output_schema`) and must write exactly one step-result object to stdout.
Live comparison checks normalized attribute values and units, category,
missing-required list, compliance status and findings, review flag, and
evidence quotes and sources rather than exact record equality, because model
confidence and raw evidence spans vary. Only a delegated step is retried
under `retry_once` or `retry_once_then_review`. A non-text case without a
tool command replays its recorded `expected.extract_text.json` when the case
contains one, so recording an OCR result keeps the case runnable offline; a
case with neither is skipped. The report counts `passed`, `failed`,
`needs_review`, and `skipped` separately; a non-zero exit means a case failed,
needs review, or the package is invalid. Use `--case <name>` (repeatable) to
run selected cases, `--output-dir <dir>` to write every produced step-result
envelope outside the package for inspection, and `--approve-review` to
simulate human approval for `review_gate` steps.

## MCP configuration and `${ENV_VAR}` resolution

`mcp.json` is the only runtime MCP configuration. It uses the common
`mcpServers` mapping, and `type` is `stdio` or `streamable-http` (never SSE).
Every secret-bearing `env` or `headers` value is a `${ENV_VAR}` placeholder;
the runtime resolves it from its own environment or secret store at launch.
Non-secret literals such as `DOCLING_MCP_CONVERSION_MODE=local` are allowed.
Never commit, log, or return resolved values.

`references/provenance.json` records each server's source URL, pinned
version, license, transport, exposed tools, and health check, plus the
package, skill, knowledge, and contract versions and hashes. Read it before
starting servers; it is the audit record, not runtime configuration.

## Deterministic script commands

Run scripts from the package root with Python 3.10+; they use the standard
library only.

```sh
python scripts/normalize_source.py --input <source-or-extraction.json> --source-name <source.txt> --source-kind text|image|pdf --step <pipeline-step-id> --output <extract_text.result.json>
python scripts/normalize_units.py --input <extract_attributes.result.json> --vocabulary references/knowledge/amazon-us-eu-apparel/vocabulary.json --output <normalize_units.result.json>
python scripts/check_completeness.py --input <normalize_units.result.json> --category <map_category.result.json> --taxonomy references/knowledge/amazon-us-eu-apparel/taxonomy.json --output <check_completeness.result.json>
python scripts/rules.py --input <normalize_units.result.json> --category <map_category.result.json> --rules references/knowledge/amazon-us-eu-apparel/rules --output <check_compliance.result.json>
python scripts/compose_record.py --attributes <normalize_units.result.json> --category <map_category.result.json> --completeness <check_completeness.result.json> --compliance <check_compliance.result.json> --output <compose_record.result.json>
python scripts/validate.py --schema <contract> --input <step-result.json>
python scripts/check_package.py --root .
python scripts/run_evals.py --root .
```

`normalize_source.py` is a helper for `extract_text`, not an eighth pipeline
step. Each script accepts either a full step-result envelope or the unwrapped
data object its pipeline input names, writes exactly one envelope to
`--output`, and exits 1 with a structured error on invalid input.

## Step policies: `on_invalid` and `review_gate`

`output.on_invalid` is mandatory on every step: `stop`, `retry_once`,
`retry_once_then_review`, or `review`. The runtime retries the same step with
the same resolved inputs and validates again; it never repairs the output by
hand. `review_gate: true` requires human approval before the next step even
when the output is schema-valid. `needs_review` routes to a human and is not
success. No free-text step exists: every step output has a contract.

## Replacing Docling

Docling is the Phase 1 default for `document.extract_text`, pinned at version
2.2.1 with `convert_document_into_docling_document` and
`export_docling_document_to_markdown`. An enterprise may replace Docling with
another OCR endpoint, local or external, by changing the `mcpServers` entry
in `mcp.json` and the `server`, `tool`, and optional `then` fields of the
`document.extract_text` capability map. The workflow, contracts, and scripts
do not change, because steps name the capability, not the tool. Update
`references/provenance.json` with the replacement's source, version, license,
transport, tools, and health check.
