---
name: unit-economics
description: Model the build cost, operating cost, acquisition economics, margins, break-even, and three-year revenue scenarios for a business idea.
---

# Unit economics

Produce the cost and revenue model section of a business report about the idea
in the task. Make the assumptions explicit and the arithmetic checkable.

## Output contract

Return a Markdown section suitable for direct inclusion in a report. Use this
structure:

1. **Assumptions table** - one row per assumption: name, value, unit, basis,
   and confidence (`high`, `medium`, `low`). Include team size and salaries,
   build time, cloud or infrastructure cost, marketing spend, price, conversion
   rate, churn, and payment fees.
2. **Build cost** - one-time cost to reach a sellable product, broken down by
   people, contractors, tools, legal, and contingency.
3. **Operating cost** - monthly cost at launch and at a stated scale, split
   into fixed and variable cost. Show the cost per customer or per order.
4. **Unit economics** - price, gross margin, customer acquisition cost (CAC),
   lifetime value (LTV), LTV:CAC ratio, payback period, and churn. Show the
   formulas and the inputs used.
5. **Break-even** - customers or revenue needed to cover monthly costs, with
   the calculation.
6. **Three-year outlook** - conservative, base, and optimistic revenue and cost
   scenarios in a table, with the assumptions that differ between them.
7. **Sensitivity and risks** - which two or three assumptions move the result
   most, and what happens if they are wrong.

## Research rules

- Use the available search or knowledge MCP tools to ground salaries, prices,
  fees, and infrastructure costs in current data. Use `web_fetch` for specific
  URLs.
- Cite external inputs with a source name, URL, and date where available.
- Label every projection as an estimate and state the year and currency.
- Show the arithmetic so a reader can reproduce each total.
- Never fabricate a benchmark. If a number is unknown, state the range you used
  and why.
- Write in the language of the original idea.
- Return the complete section as your final message. Do not claim to write
  files; the orchestrator persists your response as an artifact.
