# Build with Agent Team — PyBitmessage

A Claude Code skill for carrying out a large, **file-parallel** change in this
repository with [Agent Teams](https://www.anthropic.com/news/claude-opus-4-6) —
multiple Claude instances working in parallel in tmux split panes, messaging each
other and the lead to stay aligned. It was adapted from a generic web-app version
to fit **this project**: a single-language Python 3.14 headless daemon with an
optional Qt GUI. The contracts here are Python signatures, Qt idioms, queue/thread
messages, and the byte-exact wire — not URLs, response envelopes, or SSE.

```bash
/build-with-agent-team [plan-path] [num-agents]
```

`plan-path` defaults to `docs/modernization/PLAN.md`.

## When to use it (and when not to)

The project's **default** method is the subagent `Workflow` (deterministic fan-out
plus the adversarial review — lens finders → skeptic verifiers — that closes every
phase). Use an Agent Team only when the work splits into **file-owned parcels** that
share one convention and have low cross-file coupling.

- **Canonical fit:** the **PyQt4 → Qt6 GUI port** — `src/bitmessageqt/` is 33 `.py`
  + 17 `.ui`, 34 files still importing PyQt4, with clean per-dialog ownership. The
  modernization PLAN explicitly calls this out as "the best candidate for a parallel
  agent team (clean per-dialog file ownership + one shared Qt-idiom contract)".
- **Not a fit:** tightly-coupled daemon work — crypto, proof-of-work, the wire
  codec, `api.py`. That is characterization-test-first, byte-exact,
  golden-vector-guarded work; use the Workflow. See SKILL.md's "When to use a team
  vs. the subagent Workflow".

## Prerequisites

### 1. tmux

Already installed on this host (`tmux 3.7b`). If you need it elsewhere:

```bash
# Fedora/Nobara/RHEL
sudo dnf install tmux
# Ubuntu/Debian
sudo apt update && sudo apt install tmux
```

> **tmux note:** a new tmux session does not inherit your current shell's env vars.
> Prefer setting the flag below in `settings.json`, or export it inside tmux / your
> shell profile.

### 2. Enable Agent Teams (experimental, off by default)

Add to `~/.claude/settings.json`:

```json
{
  "env": { "CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS": "1" }
}
```

## The plan

The skill reads a markdown plan. For this repo that is
[`docs/modernization/PLAN.md`](../../../docs/modernization/PLAN.md) — the living
plan with goals, current state, **validation commands**, the deferred backlog (the
GUI port among them), the decisions not to re-litigate, and the traps. Point the
skill at a narrower plan file if you want to scope a single parcel.

A good plan for a team run makes clear: the file parcels and their ownership; the
shared contract (for the GUI port, the Qt-idiom conventions); and the acceptance
criteria + validation commands.

## Usage

```bash
# Use the default plan, auto-size the team
/build-with-agent-team

# The GUI port, four agents, explicit plan
/build-with-agent-team docs/modernization/PLAN.md 4

# A narrower parcel plan
/build-with-agent-team docs/modernization/gui-port-plan.md 3
```

The skill will: read the plan; confirm the parcel is genuinely file-parallel (else
defer to the Workflow); size the team by independent file-parcels; author the
contracts (Qt-idiom doc, exact module signatures, queue/signal tuples, wire notes);
spawn agents in parallel with per-agent validation; relay/mediate; run an
end-to-end validation; and close with the adversarial review `Workflow`.

## Agent Teams vs. subagents vs. the Workflow

| | Subagents / `Workflow` (project default) | Agent Teams (this skill) |
|---|---|---|
| **Context** | Run within / spawned from the main session | Each agent has its own session |
| **Communication** | Report back to the lead | Agents message each other directly |
| **Coordination** | Lead orchestrates (deterministic scripts) | Shared task list, self-coordination |
| **Visibility** | Results summarized to main context | Each agent visible in a tmux pane |
| **Best for** | Coupled daemon work, research, audits, the review that closes a phase | File-owned parallel builds sharing one contract (the GUI port) |
| **Token cost** | Lower | Higher (each agent is a separate instance) |

The two compose: run the team to do the file-parallel build, then close with the
subagent adversarial-review Workflow over the diff — the same pattern that has
closed every phase of this modernization.
