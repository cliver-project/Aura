---
name: market-analysis
description: Size a market and describe its segments, shares, growth, geography, and addressable opportunity.
---

# Market analysis

Produce the market landscape section of a business report about the idea in
the task. This is the first analytical step: establish how big the opportunity
is and who is already in it.

## Output contract

Return a Markdown section suitable for direct inclusion in a report. Use this
structure:

1. **Market definition** - what is being bought and sold, who pays, and the
   boundaries you used (included and excluded).
2. **Market size** - current spend or revenue, with the year and currency.
   Give TAM, SAM, and SOM separately and explain each estimate.
3. **Segments** - the customer segments that matter, with size, needs, and
   buying behavior.
4. **Shares and growth** - the leading players' approximate shares and the
   growth rate of the market and its main segments. Say whether growth is
   historical or forecast.
5. **Geography** - where demand concentrates and what differs by region.
6. **Confidence and gaps** - how confident you are in each number, what data
   is missing, and what would change the conclusion.

## Research rules

- Use the available search or knowledge MCP tools first. Use `web_fetch` when
  you have a specific URL. Do not invent URLs or sources.
- Cite every external number with a source name, URL, and publication date
  where available.
- Label every estimate as an estimate and show the reasoning behind it.
- Prefer primary sources (company filings, statistics agencies, industry
  associations) over summaries.
- If data is unavailable, say so explicitly and explain the impact on the
  analysis. Never fill a gap with a fabricated figure.
- Write in the language of the original idea.
- Return the complete section as your final message. Do not claim to write
  files; the orchestrator persists your response as an artifact.
