# Cost measurement — taken at unit 1, not at unit 2,000

The protocol requires this before full-scale execution: record actual cost, multiply
by the issue count, and if the projection is unacceptable, fix it *here*.

## The measurement

One real dispatch — U-0001, bundle A, a Haiku worker, one 32-line slice.

| | tokens |
|---|---:|
| the packet itself (5,127 bytes) | ~1,300 |
| **actual spend for the dispatch** | **24,997** |
| harness scaffolding per dispatch | ~23,700 |

The packet is 5% of what a dispatch costs. The other 95% is the subagent's own
system prompt and tool definitions, and it is paid again on every one of the 1,793
planned dispatches.

## The projection

    1,793 dispatches x 24,997 tokens  =  ~44.8M tokens

For comparison, the entire 69,933-line read contract, as raw code, is about
**227,000 tokens**. The slice strategy as designed costs roughly **197x the price of
reading the whole repository end to end**.

## Why the design assumed otherwise

The plan's economics rest on one premise: "the code slice dominates input cost and is
paid once per dispatch." That is why lenses are bundled three-to-a-pass rather than
run nine times. The premise is false here — the slice does not dominate, fixed
per-dispatch overhead does, by 19x. Bundling lenses optimises the 5%.

The same reasoning that justifies three bundles instead of nine justifies batching
units into one dispatch: both are amortising a fixed cost across more work. The plan
applied it to lenses and not to units, because it assumed the fixed cost was small.

## Caveats, stated rather than buried

- **n = 1.** One dispatch, one 32-line markdown slice. The overhead is very likely
  fixed rather than proportional — it is a system prompt, not content — but that is
  inference, not measurement. A second data point at a larger slice would settle it.
- `runner.sh` uses `claude -p` rather than the Agent tool. Its per-invocation overhead
  is probably similar in kind but has not been measured. It could be smaller.
- Haiku tokens are cheap per unit. 44.8M of them is still 44.8M.

## Options

1. **Batch units per dispatch.** 10 units per worker cuts ~1,793 dispatches to ~180
   and the projection to roughly 5M tokens. Costs some lens focus per slice, and
   needs the packet prefix rewritten for N slices — a spec amendment with a stated
   justification, which §7 explicitly permits.
2. **Fewer Opus agents, broader reads.** ~227k tokens for a full pass over the
   contract, plus adjudication. Two orders of magnitude cheaper than the current
   design, and it sees across files, which is where this repo's remaining defects
   live now that the gate sweeps up the local ones.
3. **Proceed as designed** at ~44.8M tokens, on the argument that maximum recall on
   every line is worth it and Haiku tokens are cheap.

Not a decision for the agent that measured it.
