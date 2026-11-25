---
name: product-attribute-structuring
description: Structure messy supplier copy or OCR text into an evidence-backed Amazon US apparel product record, including category mapping and compliance findings.
---

## When to use

Use this harness when an Amazon US apparel listing must be structured from
messy supplier copy, a supplier image, or OCR text. Phase 1 supports product
types `SHIRT` and `DRESS`, marketplace `ATVPDKIKX0DER` (Amazon US), locale
`en_US`, and currency `USD`.

Do not use it for other marketplaces, locales, currencies, or product types;
the contracts reject them. The harness produces a reviewed product record, not
a live listing: it never publishes, prices, or merges anything.

## Inputs

The pipeline declares one input, `product`, validated by
`references/contracts/product-input.schema.json`:

- `product_id` — stable identifier copied into every step and the final record.
- `source_uri` — package-relative path to the supplier copy or OCR source.
- `marketplace` — `ATVPDKIKX0DER`; `locale` — `en_US`; `currency` — `USD`.
- `category_hint` — optional `SHIRT` or `DRESS`; category mapping may disagree.

The source file may be plain text, an image, or a PDF. Step inputs come only
from these fields, earlier step outputs, and package files; the runtime
resolves `${inputs...}` and `${steps...}` references declared in
`references/pipeline.json`. Hidden conversation history is never an input.

## Workflow

| Step | Executor | Capability or script | Output contract |
|---|---|---|---|
| `extract_text` | tool | capability `document.extract_text` (Docling) | `references/contracts/ocr-text.schema.json` |
| `extract_attributes` | agent | skill step `extract_attributes` | `references/contracts/product-attributes.schema.json` |
| `normalize_units` | script | `scripts/normalize_units.py` | `references/contracts/product-attributes.schema.json` |
| `map_category` | agent | skill step `map_category` | `references/contracts/category-mapping.schema.json` |
| `check_completeness` | script | `scripts/check_completeness.py` | `references/contracts/completeness-report.schema.json` |
| `check_compliance` | script | `scripts/rules.py` | `references/contracts/compliance-report.schema.json` |
| `compose_record` | script | `scripts/compose_record.py` | `references/contracts/product-record.schema.json` |

**extract_text.** Call the capability from the `capabilities` map. Docling is
called twice: first `convert_document_into_docling_document`, then
`export_docling_document_to_markdown` on the returned document. For a plain
text source, skip Docling and read the file. Pass the Markdown to
`scripts/normalize_source.py` with `--source-name`,
`--source-kind text|image|pdf`, and the extraction step id as `--step`; it
emits the `ocr-text` payload (full text, pipe tables, and source) in a
step-result envelope. The script is a helper for `extract_text`, not a
separate step.

**extract_attributes and map_category.** These are agent steps. Read the
step's declared input, follow its output contract, and return one step-result
object (see Output format). `extract_attributes` emits only the 16 attribute
keys defined by `product-attributes.schema.json`; `map_category` chooses
`SHIRT` or `DRESS` from the taxonomy and gives a browse path and confidence.

**Script steps.** Run the declared script with the step's resolved input
files; each script writes one step-result envelope. Deterministic steps are
not model judgment: never hand-write their reports or edit their output.

## Output format

Every step, including an agent step, emits exactly one JSON object matching
`references/contracts/step-result.schema.json`. For an agent step, the final
assistant message is that object and nothing else: no prose, no Markdown
fences, and no second envelope. Required envelope keys are `schema_version`,
`skill`, `step`, `status`, `data`, `artifacts`, `evidence`, `warnings`, and
`error`; `error` is null unless `status` is `failed`, where it carries a
structured code and message. Step ids in `references/pipeline.json` use only
letters, digits, `_`, and `-`, because expected files and outputs are named by
step id.

`data` is validated against the step's output contract. Every contract sets
`additionalProperties: false`, so unknown fields are rejected. Every
attribute carries `value`, `raw`, `unit`, `confidence` (0-1), and at least one
evidence span with a source, locator, and quote. Never invent a value, an
evidence span, or a confidence.

## Validation

Validate a step output with the packaged reference validator:

```sh
python scripts/validate.py --schema references/contracts/product-attributes.schema.json --input step-result.json
```

The validator unwraps a step-result envelope by default; add `--data-only`
when the input is already the `data` object. On invalid output, follow the
step's `output.on_invalid` policy from `references/pipeline.json`:

- `stop` — fail the run and record the structured error.
- `retry_once` — retry the step once, then stop.
- `retry_once_then_review` — retry once, then route to human review.
- `review` — route to human review without retrying.

A step with `review_gate: true` needs human approval before the next step even
when its output is schema-valid. Run `python scripts/check_package.py --root .`
once before execution to confirm the package structure, including the fixed
interface of the packaged eval runner: a `product` input, one
`document.extract_text` tool step with a `uri` input, and only the runner's
mapped scripts with their exact input keys.

Run the packaged golden cases with `python scripts/run_evals.py --root .`.
Replay mode is offline and deterministic: it validates the package, replays
the expected agent outputs and any recorded non-text extraction, executes the
text extraction helper and every script step, validates every envelope against
its contract, and compares the final record with
`references/examples/<case>/expected.compose_record.json`. It also verifies
that the final `product_id` matches `input.json` and that every evidence quote
is an exact substring of the extracted text or a table row, contains its
attribute's `raw` text, and cites the extraction's source name. The run is
live when either command is supplied:
`--agent-command <command>` delegates the agent and validator steps to a
runtime that reads one JSON request from stdin and writes one step-result
object to stdout; `--tool-command` does the same for image and PDF text
extraction. Steps without a matching command are replayed. A non-text case
without a tool command uses its recorded `expected.extract_text.json` and is
skipped when the case has none. The runner never calls a model or an MCP
server itself.

## Knowledge

Read knowledge only when a step needs it; do not load the dataset up front.

- `references/knowledge/amazon-us-eu-apparel/taxonomy.json` — `map_category`
  (product type and browse path) and `check_completeness` (required attribute
  order).
- `references/knowledge/amazon-us-eu-apparel/vocabulary.json` —
  `normalize_units` only (units, materials, colors, sizes, genders, size
  classes, and size systems).
- `references/knowledge/amazon-us-eu-apparel/rules/` — `check_compliance`
  only; every finding cites its rule id and public evidence URL.

The dataset manifest records its version, retrieval date, and sensitivity. Do
not edit knowledge files during a run.

## Failure and review

`status: "needs_review"` is not success. Route it to human review before the
record is used; `compose_record` sets it when required attributes are missing,
compliance blocks, or any confidence is below 0.6. `status: "failed"` carries
a structured `error` with `code` and `message`; do not continue the run.

Never invent a missing value. Leave the attribute out and let the
completeness report list it. Ambiguous material, color, or category mappings
keep their evidence and lower confidence rather than guessing. A human
reviewer decides; the harness never publishes the record.

## File map

- `SKILL.md` — this entry point.
- `references/pipeline.json` — the machine-readable seven-step workflow and the capability map.
- `references/contracts/` — the eight JSON Schema Draft 2020-12 contracts.
- `references/knowledge/amazon-us-eu-apparel/` — taxonomy, vocabulary, rules, and source notes.
- `references/examples/` — this harness's golden cases and expected step outputs.
- `references/integration.md` — enterprise wiring, harness contract, and exact script commands.
- `references/provenance.json` — package, skill, MCP, knowledge, and contract provenance.
- `scripts/` — deterministic helpers, the reference validator, the package checker, and the golden-case runner.
- `assets/templates/product-record.template.json` — empty product-record skeleton.
- `assets/size-matrices/amazon-apparel.json` — US size matrices for `SHIRT` and `DRESS`.
- `mcp.json` — runtime MCP server configuration with `${ENV_VAR}` placeholders.
