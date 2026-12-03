# Antigravity in the Development Chamber

The candidate is [one project rule](judgment/rules/AGENTS.md). For an isolated project, put its contents in the project-root AGENTS.md. To distribute exactly those bytes as an enableable plugin, use the adjacent manifest and rules directory. Choose one carrier per workspace. This branch is an experiment; starting Antigravity in the configuration repository itself also brings its existing repository instructions into scope.

## Experimental question

Can a small instruction change what the next decision depends on? A person can suggest a dashboard while exploring why decisions keep getting lost. A useful response can follow one decision to its recipient, discover that approval never arrived, and preserve the dashboard idea for later. If the person actually commissions a dashboard, the appropriate response changes. The same distinction matters when a failed search is taken as proof that a source is absent. These cases motivated the rule; neither example is an observed behavior of the candidate.

The rule gives the model discretion to find a consequential unknown, use a different source or arrangement, and test a result at the point of use. The human retains authority over purpose. The instrument supplies the rule and any recruited methods. The model supplies reasoning. The environment determines available sources, tools, permissions and feedback. The work produced in a particular encounter belongs to that combination. Independent human learning requires a subsequent unaided performance; even a successful model comparison could establish only an incremental configuration effect in those conditions.

## What changed the design

- At the v1-archive tag, the global constitution combined partnership, cold-process verification and automatic routing. At base 9278514, the repository added a shared cognitive core and explicit causal diagnosis. Its own episode log describes a cloud/local mismatch, premature construction and defects missed by green benchmarks. Preserve the distinctions in one rule and keep existing mechanical protections separately available. A prose rule supplies no deterministic enforcement.
- The Forge kernel and workspace contract at 5280f1a separate method from evidence and authority, make native reasoning a valid choice, and tie verification to the recipient. The session guard distinguishes declarations from execution. The experimental rule carries those judgments without a required declaration, registry lookup or review on routine turns.
- The earlier task-137 conversation reported one expensive recovery under Constitutive where the other two arms stopped, and a test that reached a previously mocked seam. This is historical, reported evidence from a different configuration. It motivated the paired recovery/missing-source cases and the conditional alternate-route sentence. That sentence could still add cost without improving recovery.
- The existing Development Chamber freezes qualification before the subject, snapshots candidates, permits a removal replay and records failures. Its executable governs this experiment, outside the shipped configuration. Role subprocesses here use deterministic adapters. An independently reproduced install is evidence about the carrier.

## Control surfaces considered

| Intervention | What it can change | Evidence or decision |
|---|---|---|
| User request, worktree, source availability and fresh session | Task, authority and accessible ground truth before generation | Isolated source copies and per-case workspaces. A previous conversation, extra directory or global rule can change the result. |
| Model, effort, execution mode, permissions, sandbox and per-session settings | Available reasoning, tools and execution conditions | Inspected 1.5.23 CLI help. Permissions remain host-owned. A signed-in runner is necessary for the CLI model arm. |
| Project or personal AGENTS.md/GEMINI.md, discovery roots, manifests and inheritance | Context present before the first decision | Smallest project candidate. Rules accumulate across scopes. Opening a subfolder within this existing repo is an inadequate isolation method. |
| Custom primary agent / system instructions, tool allowlist, inheritance | Opening instructions and available operations | Stronger intervention also changes defaults or requires explicit selection. No identified need to remove the native agent's capabilities. |
| SDK templated or raw system instructions and local-model backend | Identity, prompt sections, runtime and model | Deeper accessible developer interface. Raw instructions replace default SDK scaffolding. A new SDK application or different local model introduces a different instrument or intelligence. Documentation inspected; no SDK inference benchmark. |
| Rules with triggers, progressive skills, workflows/commands, MCP and plugins | When specialist knowledge or an external operation is available | Used only the plugin carrier. A domain method remains valuable when the task needs its actual expertise or assets. |
| Lifecycle hooks, durable state and independent review | Mechanically enforceable boundaries, continuity and independent evidence | Existing implementations remain comparators. Native hooks, organization policy, IDE and remote services were not exercised end to end here. |
| Headless output, usage, revisions and recipient action | Evidence after action | CLI receipts for installation. Prepared model arm checks successful native completions and records answers, time and token usage when supplied. Real recipient use remains open. |

Official references: [discovery](https://antigravity.google/docs/customization-discovery), [CLI](https://antigravity.google/docs/cli/reference), [custom agents](https://antigravity.google/docs/subagents), [plugins](https://antigravity.google/docs/build-plugins/), [SDK personas](https://antigravity.google/docs/sdk/personas), [headless output](https://antigravity.google/docs/cli/headless/).

## Results and limits

| Condition | Native observations | Interpretation |
|---|---|---|
| Single project file presented to plugin validator | Missing plugin manifest | Valid project-rule layout according to discovery documentation. The package lifecycle tests have an unmet prerequisite. |
| Manifest and rule | Strict validator counted one rule; fresh install listed it enabled; installed bytes matched; disable, enable and physical uninstall worked | Qualified as a reversible distribution mechanism on Linux CLI 1.5.23. |
| Replay removing the rule | Enable, disable and uninstall still worked; enumeration of the rule and exact installed bytes failed | A successful install and working toggle can coexist with an empty instrument. |
| Native versus project rule, same requested model | Blocked in this environment. Native model inventory required sign-in | Zero behavioral pairs. No ranking of model judgment, user mastery, or combined capacity. |

See [the run receipts](receipts.json). A first packaging attempt omitted the manifest and earned an unresolved result. After restoration the lifecycle passed. Blind review reproduced the mechanics, tested source removal, and identified that the initial control collapsed one prerequisite failure into five false flags. The comparator now actually invokes strict validation on that control. In the compact receipts the Chamber schema still expresses dependent cases as false. A second review finding led to explicit behavioral ablation and preservation of the exact adapter, rule, and conditions per run.

## Reproduce

Requires Python 3.10+, git, the December 3 Development Chamber (chamber.py SHA-256 fcb56ebfae194c54de5efb4fe76323887b6c040dea0a295cdd423bfb0fe1f8c3), and Antigravity CLI. From this directory, supply an unused output directory outside the repository. Mechanics creates disposable homes. Behavior uses the signed-in CLI environment and fresh synthetic Git workspaces. Use a dedicated signed-in test profile with documented global rules/plugins and the same model and effort across arms. Rules from a personal profile can affect both arms.

```sh
export CHAMBER_AGY="$(command -v agy)"
python trial.py mechanics --chamber /path/to/chamber.py --store /tmp/chamber-mechanics
python /path/to/chamber.py replay /tmp/chamber-mechanics/rounds/ROUND --variant '{"without":["rule"]}' --store /tmp/chamber-removal
export CHAMBER_MODEL="<exact model identifier from agy models>"
python trial.py behavior --chamber /path/to/chamber.py --store /tmp/chamber-native
python trial.py behavior --baseline brief --chamber /path/to/chamber.py --store /tmp/chamber-brief
```

The two behavior comparisons test project files. They do not test model ingestion through an installed plugin. Cases cover source revision, unresolved authority, recovery from an incomplete index, a genuinely missing source, and feasibility. One run gives one observation per case and condition. Cases are public and the order is fixed. A different host requires a fresh run with its own executable paths.

A consequential holdout would give the same real commission to native, short-rule, candidate and current Crucible conditions in counterbalanced fresh sessions. Change one governing fact between matched cases; include an exploratory request that should end without construction. Have a recipient, blind to condition, decide whether they can take the next action from each output. Record unsupported commitments, missed recoveries, unnecessary work, tokens, time and steering. Prefer the shorter intervention on ties. Inherit a change only after its gain survives removal/reinstatement and fresh work. Whether the wielder can independently reuse a principle calls for a separate later task.
