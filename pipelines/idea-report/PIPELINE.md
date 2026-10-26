---
name: idea-report
description: Turn a raw business idea into a market, competitor, and economics report.
runner: cliver
tools: read-only
mcp: all
commit: true
result_status: reported
---

# Idea report

Turn the requirement's idea into a decision-ready business report. Each step
writes one part of the analysis. The last step reads every earlier result and
writes the combined report. Cite sources and state confidence for estimates.

| Step | Title | Skill | Deliverable |
|------|-------|-------|-------------|
| market | Market landscape | market-analysis | docs/reports/{key}-market.md |
| competitors | Competitor landscape | competitor-scan | docs/reports/{key}-competitors.md |
| economics | Cost and revenue model | unit-economics | docs/reports/{key}-economics.md |
| report | Business report | business-report | docs/reports/{key}-business-report.md |
