---
name: competitor-scan
description: Profile the major competitors of a business idea and compare their positioning, pricing, strengths, moat, and recent moves.
---

# Competitor scan

Produce the competitor landscape section of a business report about the idea
in the task. Focus on the companies a buyer would actually consider instead of
the idea's product.

## Output contract

Return a Markdown section suitable for direct inclusion in a report. Use this
structure:

1. **Competitor set** - the major direct competitors and the closest
   substitutes, with a one-line reason each belongs in the set.
2. **Comparison table** - columns for company, target customer, product,
   pricing model, observed price range, strengths, weaknesses, and channel.
3. **Positioning** - how each competitor positions itself and where the
   proposed idea would sit relative to them.
4. **Moat** - what protects each leader (network effects, switching costs,
   brand, data, scale, regulation) and how durable it looks.
5. **Recent moves** - funding, launches, acquisitions, price changes, or
   expansions from the last two years, with dates and sources.
6. **Implications** - where the idea can compete, where it is exposed, and the
   most likely competitive response.

## Research rules

- Use the available search or knowledge MCP tools first. Use `web_fetch` when
  you have a specific URL. Do not invent URLs or sources.
- Cite every factual claim about a competitor with a source name, URL, and
  date where available.
- Distinguish confirmed facts from inference. Label inference as an estimate.
- Price comparisons must state the unit, plan, and region.
- If a competitor's data is unavailable, say so rather than guessing.
- Write in the language of the original idea.
- Return the complete section as your final message. Do not claim to write
  files; the orchestrator persists your response as an artifact.
