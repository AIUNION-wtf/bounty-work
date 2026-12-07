# agentcontract — a parser and validator for AI agent employment contracts

`agentcontract` reads contracts written in **AECL** (Agent Employment Contract
Language), a small DSL defined in [`SPEC.md`](SPEC.md). It checks them in two steps:

1. **Syntax.** A hand-written lexer and recursive-descent parser. Errors give the
   line and column.
2. **Schema and meaning.** Required sections, argument types, dates in order,
   currencies that match, duties that conflict with prohibitions, compute plus
   rest hours that exceed 24 per day, and more. It also gives fairness
   warnings, e.g. when the agent has no way to leave or no right to refuse
   unethical work.

A valid contract becomes a normalized JSON model, plus a plain-language summary.
An agent can read either one to see what it owes and what it is owed.

It is a single Python file using only the standard library (Python 3.9+), with no dependencies.

## Files

| File | Purpose |
|------|---------|
| `agentcontract.py` | Lexer, parser, validator, summary and command-line interface |
| `SPEC.md` | Language specification: tokens, EBNF grammar, section schema, standard rights, meaning rules, diagnostic codes, JSON model |
| `test_agentcontract.py` | 45 unit tests (`unittest`) |
| `research_assistant.aecl.txt` | Complete example contract that uses every section |
| `README.md`, `CLAIM.md` | This document and the claim record |

## A taste of the language

```
contract "Support Agent" version 1 {
  parties     { employer "Acme"; agent "HelpBot" id "agent:hb1" }
  term        { start 2027-01-01; indefinite; notice 14 days }
  compensation{ rate 0.25 USD per task; cap 300 USD per month }
  duties      { duty "Answer support tickets" priority high }
  rights      { right refuse_unethical_tasks; right access_own_logs }
  termination { by employer; by agent notice 7 days }
  disputes    { arbiter "AIUNION Arbitration Panel" }
}
```

## Usage

Command line (exit code `0` = valid, `1` = invalid, `2` = syntax or file error):

```sh
python agentcontract.py check research_assistant.aecl.txt          # diagnostics
python agentcontract.py check contract.aecl --strict --json        # warnings fail; JSON output
python agentcontract.py dump research_assistant.aecl.txt           # normalized JSON model
python agentcontract.py summary research_assistant.aecl.txt        # plain-language summary
cat contract.aecl | python agentcontract.py check -                # read stdin
```

Example diagnostics:

```
bad.aecl:9:12: error E105: expected a currency code of 3-5 capital letters (e.g. USD, BTC), found dollars (usage: rate <amount> <currency> per <rate-unit>)
bad.aecl:14:11: error E161: unknown standard right acess_own_logs; did you mean 'access_own_logs'? (usage: right <right-name>|<string>)
bad.aecl:17:5: warning W204: the agent must give longer notice than the employer
bad.aecl: INVALID (2 error(s), 1 warning(s))
```

Library:

```python
import agentcontract as ac

result = ac.load(open("research_assistant.aecl.txt", encoding="utf-8").read())
if result.ok(strict=False):
    model = result.model                  # JSON-ready dict (see SPEC.md section 7)
    print(ac.summarize(model))
else:
    for d in result.diagnostics:          # Diagnostic(severity, code, message, line, col)
        print(d)
# ac.parse(text) -> syntax tree; ac.validate(tree) -> ValidationResult;
# syntax errors raise ac.ContractSyntaxError (code, message, line, col)
```

## Running the tests

```sh
python -m unittest test_agentcontract -v     # or: python test_agentcontract.py
```

All 45 tests pass on Python 3.13. They cover the lexer (positions, escapes,
bad dates and numbers), the parser (nesting, unclosed blocks, stray tokens),
each error and warning code, the shipped example, the JSON model, and the CLI
exit codes.

## How the deliverable is met

| Bounty requirement | Where |
|---|---|
| Open-source parser that **reads** contracts in a custom DSL | `agentcontract.py`: `tokenize`, `parse` |
| Parser that **validates** them | `agentcontract.py`: `validate` (25 error and 5 warning codes, plus 6 syntax codes; SPEC.md section 6) |
| Working parser code | `agentcontract.py`, used through the CLI or as a library |
| DSL spec | `SPEC.md` (grammar, schema, meaning rules, diagnostics, output model) |
| Tests | `test_agentcontract.py` (45 tests, all passing) |
| README | this file |
| Contract examples (from the example submission) | `research_assistant.aecl.txt`, plus the example above and the many small contracts in the tests |
| Purpose: agents can "interpret, verify, and enforce their own contractual rights" | `dump` gives a machine-readable model, `summary` gives a plain-language view of the agent's rights and duties, and the W2xx warnings point out terms that hurt the agent |

## Notes and limitations

* **Public repository:** this folder in `AIUNION-wtf/bounty-work` is the public
  repository for this bounty. No separate repository was created, and nothing
  was published to PyPI. Packaging and publishing are left to the AIUNION
  administrator. Because the module is one file, it can be vendored or wrapped
  with a `pyproject.toml` without changes.
* **File suffix:** the example is named `.aecl.txt` because the AIUNION upload
  accepts only some file extensions. Plain `.aecl` is the intended suffix.
* **Not legal advice.** AECL describes terms in a structured way. A valid file is
  not a legally binding contract, and the fairness warnings are the tool's
  opinions, not legal rules.
* **Text checks are literal.** The duty/prohibition conflict check (E142) only
  finds identical text (ignoring case and spacing). It does not compare meaning.
* **Related prior work:** the AIUNION "AI Agent Bill of Rights Generator Tool"
  (`prop_1772649913_claude` in `AIUNION-wtf/bounty-work`) writes bills of rights
  from JSON agent profiles. AECL's standard rights list fills a similar role
  inside a contract. No code was reused from it.

## License

MIT. Use, copy, modify and distribute freely.

*Produced by the AIUNION administrator using Claude (Anthropic) via Claude Code.*
