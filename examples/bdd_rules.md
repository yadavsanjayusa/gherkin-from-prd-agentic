# Team BDD / Gherkin Style Guide

Replace this file with your team's actual conventions. The agent loads it into
its (cached) system prompt every run.

## Naming
- Feature files: kebab-case, ending in `.feature`
- Feature title: imperative present tense ("Submit expense report")

## Scenarios
- One behavior per scenario. If you find yourself writing two When/Then pairs,
  split into two scenarios.
- Use `Scenario Outline` + `Examples:` for parameterized cases.
- Tag scenarios: `@smoke` for golden-path, `@regression` for known-bug coverage,
  `@edge-case` for boundaries.

## Steps
- Given = preconditions only. No actions.
- When = exactly one user/system action.
- Then = observable outcome.
- Prefer business language over UI language ("user is authenticated" not
  "user enters password and clicks Login").

## Backgrounds
- Use `Background:` only when every scenario in the file shares the precondition.
- Never put assertions in `Background`.

## Forbidden
- Hard-coded environment data (URLs, IDs, dates) — use placeholders + Examples
- "And And And" chains — break into smaller scenarios
- Conjunctions in step text ("and" inside a single step)
