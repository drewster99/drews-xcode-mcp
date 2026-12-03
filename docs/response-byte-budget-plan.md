# Response byte budget: plan

Status: ON HOLD (owner decision, 2026-12-03). Layers 2 and 3 are not approved
and not implemented.

Layer 1 was settled separately and differently from this plan's first draft:
the structured copy is switched off and the text copy kept. See "Tool Results
Are Sent Once, As Text" in CLAUDE.md. The Layer 1 section below is kept as the
record of the client tests behind that decision.

## Problem

Tool responses can be far larger than a client can use. Every existing limit
counts lines or entries; none counts bytes. One long line or one long console
entry defeats the limit.

## Goal

1. No tool returns more than a fixed number of bytes.
2. Any response that is within the limits today is returned byte-for-byte
   unchanged. This is the main safety property and it is tested directly.
3. Truncation is never silent: the response says what was cut and where the
   full data is.

## Non-goals

- No change to any verdict (`build_failed`, test pass/fail, run status).
- No change to which diagnostics are selected or in what order.
- No change to return shape for responses within the limits.
- None of the held proposals from the /stupid pass (test outcome classifier,
  build outcome enum, runtime-log JSON shapes, threading) are part of this.

## Verified facts

Measured on this machine, mcp 1.29.0.

| Fact | Evidence |
|---|---|
| Every response is sent twice on the wire | All 29 tools return `-> str`, so FastMCP gives each an output schema and returns the string both as text content and as `structuredContent.result`. Probe: 1,000-char result came back as 1,000 chars of content plus a 1,000-char `result`. |
| `@mcp.tool(structured_output=False)` stops the second copy | Probe: output schema `None`, one content item. |
| Real compiler diagnostics are short | 73 cached build logs: error lines max 236 chars, warning lines max 617 chars. |
| Build-log command lines are long | Longest line 36.5 KB; median longest line 16.5 KB. |
| The failure "log tail" is the build tools' size hazard | Last 25 non-blank lines: median 6.8 KB, max 14.5 KB. Worst case is 25 lines of any length. |
| Normal build responses are small | Status succeeded: median 1.5 KB, max 5.6 KB. |
| One long line defeats `max_lines` | codex probe: one 64 KB diagnostic gives a 64.3 KB response at `max_lines=1`. |
| Runtime `max_lines` caps only regex matches | `_format_structured_logs` also emits up to 5 errors and 2 warnings with context, plus 10 trailing entries, each of any length. codex probe: one 64 KB entry gives 192.8 KB. |
| Test failure text is stored twice | `failures[].message` and the joined `failure_message` (`utils/xcresult.py`). No cap on count or length. |
| `max_lines` has no upper bound | `validate_max_lines` only requires a positive integer. |

Not measured: real console entry lengths (no readable Launch bundle on this
machine), real test failure message lengths, real `list_project_tests` sizes.

Not verified: whether a client counts `structuredContent` against its context
or output limit, and the exact output limit of any client.

## Design

Three layers. Layers 2 and 3 can each ship alone; Layer 1 is done (text only).

### Layer 1: the duplicate copy — NOT to be changed for now

Every response goes out as text content and again as
`structuredContent.result`. Neither copy can be removed today without
breaking a client in use. Tested 2026-12-03 with a probe server whose two
copies held different text:

| Client | Copy its model receives | Text copy removed | Structured copy removed |
|---|---|---|---|
| Claude Code 2.1.325 | structured only | works | not tested |
| Codex CLI 0.172.0 | both | works | works |
| agy 1.4.11 | text only | breaks (empty result) | works |
| macos-agent-smith | text only (read from source, not run) | breaks ("(no content returned)") | works |

Agent Smith: `MCPClientHost.swift` passes only `result.content` to
`normalize`. Its SDK (swift-sdk 0.12.1) does decode
`CallTool.Result.structuredContent`; the app never reads it.

Dropping the text copy becomes possible only after Agent Smith reads
`structuredContent` when present, and agy does the same.

Outcome: the structured copy was switched off instead
(`server.STRUCTURED_TOOL_OUTPUT_ENABLED = False`). Claude Code was then tested
with a text-only result and delivers it to the model unchanged.

### Layer 2: element caps at the producers

Caps are applied where the response is built, so JSON stays valid and the
kept part stays useful. One helper module, `utils/response_budget.py`:

```python
def truncated(text: str, max_characters: int) -> str:
    """Return text unchanged if it fits; else its head plus a marker
    stating how many characters were removed."""
```

Marker format, one line, always the same so a caller can recognize it:
`… [truncated: 35,214 of 36,214 characters omitted]`

Where the caps go:

| Producer | Element capped | Proposed cap |
|---|---|---|
| `extract_build_errors_and_warnings` | each error/warning line | 1,000 characters |
| same | each log-tail line | 1,000 characters |
| `_supplement_with_xcactivitylog_warnings` | each rendered line | 1,000 characters |
| `_format_structured_logs` | each entry `content`, wherever it appears (errors, context, warnings, matches, trailing) | 2,000 characters |
| `extract_test_results_from_xcresult` | each failure message | 2,000 characters |
| same | number of failed tests detailed | 50, with a count of the rest |
| `list_project_tests` | each fallback error line | 1,000 characters |

The 1,000-character line cap is above every real diagnostic measured (max
617), so it changes no real diagnostic seen so far. It cuts only the long
command lines that appear in tails.

The full, uncut data already exists on disk for builds and runs
(`full_log_path`) and tests (`xcresult_path`). The caps do not touch those.

When a producer truncates anything it adds one additive key, for example
`"truncation": {"lines_truncated": 3, "max_line_characters": 1000}`. The key
is absent when nothing was cut, so unaffected responses stay byte-identical.

### Layer 3: total budget, enforced centrally

Element caps do not bound the total, because `max_lines` is caller-supplied
and unbounded, and several tools have no caps at all (`get_directory_tree`
allows 5,000 lines; `list_project_tests` lists every test).

One guard at the tool boundary, applied to every tool in `server.py`:

1. Measure `len(result.encode("utf-8"))`.
2. If it is within `MAX_RESPONSE_BYTES`, return it unchanged.
3. If it is over: write the complete response to the cache directory
   (`~/Library/Caches/xcode-mcp-server/logs/response-<hash>.txt`), and return
   a short plain-text message stating the tool, the size, the limit and the
   file path.

The over-limit message is deliberately not a truncated copy of the response:
cutting a JSON string in the middle produces invalid JSON, and guessing which
half matters is the tool-specific job of Layer 2. Layer 3 is the net that
guarantees goal 1 for every tool, including ones Layer 2 does not cover.

Proposed `MAX_RESPONSE_BYTES`: 32 KB. Largest normal response measured is
5.6 KB, so there is wide headroom. The value is a named constant.

## Order of work

Each phase: write the tests, prove the new ones fail, implement, run every
test, recheck, then stop for review. No phase changes a verdict.

**Phase 0 — pin current behavior (tests only).**
Golden test: run the current extractor over the real cached build logs and
record the outputs. Later phases must reproduce them exactly for every log
whose lines are all under the cap. Same idea for canned runtime entries and
canned test-result trees.

**Phase 1 — Layer 3 (central guard).**
Smallest change with the largest guarantee. Touches `server.py` only.

**Phase 2 — Layer 2 for the build tools.**
`extract_build_errors_and_warnings` and the supplement.

**Phase 3 — Layer 2 for runtime output.**
`_format_structured_logs`.

**Phase 4 — Layer 2 for tests and enumeration.**

Layer 1 is not scheduled; see its section.

## Validation

A phase is done only when all of these hold.

1. Phase 0 golden outputs are reproduced byte-for-byte for every input within
   the caps.
2. For adversarial inputs (one 64 KB line; 10,000 lines; `max_lines` 1 and
   100,000; 64 KB console entry; 500 failed tests; non-ASCII and emoji text),
   every response is at most `MAX_RESPONSE_BYTES` and, where the tool returns
   JSON, parses as JSON.
3. Every truncated response names the full-data path and that file exists and
   contains the uncut data.
4. `summary` counts (`total_errors`, `total_warnings`, `showing_*`,
   `total_tests`, `failed`) are identical with and without truncation.
5. All existing tests pass unmodified.
6. End-to-end check through a fresh `claude -p` dev-server instance on one
   real project: one succeeding build and one failing build return the same
   text as the deployed server for the same project state.

## Decisions for the owner

1. `MAX_RESPONSE_BYTES`: 32 KB proposed.
2. Line cap 1,000 characters; console entry and failure message cap 2,000
   characters; 50 failed tests detailed. All proposed.
3. Layer 1: decided — structured copy off, text kept.
4. Over-limit behavior in Layer 3: short message plus file path (proposed), or
   an error.
5. Should `max_lines` get an upper bound? Not proposed here: it would reject
   calls that work today. Layer 3 already bounds the result.

## Known limits of this plan

- It bounds size. It does not make any verdict more correct.
- Layer 3's over-limit message changes the response shape for responses that
  are over the limit. Those responses are the ones causing problems today.
- JSON escaping (`json.dumps` default) writes each non-ASCII character as 6
  or 12 ASCII characters, so the guard measures the final serialized string,
  not the input.
- Caps for console entries, failure messages and test counts are not backed
  by measurements yet; they need real data before they are fixed.
