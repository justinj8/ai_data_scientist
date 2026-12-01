# Demo video script (60-90 seconds)

Record at 1440x900 in the light theme, then repeat a short clip in dark. Start with `docker compose up --build`
and a model key added in Settings (the briefing itself needs no key; Ask does).

1. **Load and brief (0:00-0:15).** Click *Load sample data*. The briefing appears on its own: a short list of
   findings, each with a chart except the data-quality summary. Say that the numbers are computed in code.
2. **Open a finding (0:15-0:25).** Click one finding (for example the A/B test lift in `experiment.csv`) to see
   its chart and the numbers behind it.
3. **Ask a follow-up (0:25-0:50).** Press the follow-up on the finding, or type *"What predicts customer
   churn?"*. Watch the answer stream in under its headline. Open *How I got this* to show the plan, the code
   and the tool results. Point at the *Verified* stamp.
4. **Pin and reorder (0:50-1:05).** Pin the answer's chart to the Board. Open the Board and drag a card to a new
   position (or reorder with the keyboard: space, arrows, space).
5. **Export (1:05-1:15).** Export the board as a notebook, and mention the Markdown report.
6. **Restart (1:15-1:30).** Run `docker compose restart app`, reload the browser, and show that the workspace, its
   data, the briefing and the Board are all still there. Mention that Python variables are not restored.

Optional: press Cmd+K to show the command palette, and open a table in the inspector.

Suggested resume bullets (fill in the numbers from `evals/results/results.md`; the eval has not been run yet, so leave the accuracy blank):

- Built an AI data-scientist agent (FastAPI, React/TypeScript) that answers plain-English questions over CSV/Excel
  files and six live databases by planning analyses and calling 12 tools: SQL, a stateful Jupyter kernel, and
  tested statistics, ML, forecasting, anomaly-detection and segmentation routines.
- Added an automatic briefing (findings computed in code, optional AI wording checked by numeric grounding), streaming answers, and saved SQLite workspaces that survive restarts.
- Designed a provider-neutral agent loop supporting Claude, GPT and Grok, with API-key and ChatGPT-plan
  sign-in (OAuth 2.0 + PKCE), and encrypted local credential storage.
- Added answer verification (numeric grounding plus an LLM critic with one revision round); reached __% accuracy
  on a 24-question ground-truth evaluation built from synthetic data with planted effects.
- Enforced read-only data access (sqlglot SQL guard, read-only DB sessions, a token-protected kernel data bridge);
  shipped with 463 backend tests, 181 frontend tests, CI and a one-command Docker Compose stack.
