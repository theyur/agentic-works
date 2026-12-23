// Runs review.workflow.js with stubbed Workflow globals.
// usage: node wf_harness.mjs <script.js> <scenario.json>
// scenario: { args, plan (object|null), reviews: { label: result|null }, judges: { label: result|null } }  -> prints { result, calls, logs }
import { readFileSync } from 'node:fs'

const [scriptPath, scenarioPath] = process.argv.slice(2)
const src = readFileSync(scriptPath, 'utf8').replace(/^export const meta/m, 'const meta')
const sc = JSON.parse(readFileSync(scenarioPath, 'utf8'))
const calls = []
const logs = []
const emptyReview = role => ({ role, inspected: [], coverage: 'full', uncertainties: [], missing_evidence: [], focus_results: [{ item: 1, status: 'done', note: 'a:1' }], candidates: [] })

async function agent(prompt, opts) {
  calls.push({ label: opts.label, agentType: opts.agentType, model: opts.model, effort: opts.effort, prompt })
  if (opts.agentType === 'pr-expert-planner') return structuredClone(sc.plan)
  if (opts.agentType === 'pr-expert-judge') {
    if (sc.judges && opts.label in sc.judges) return structuredClone(sc.judges[opts.label])
    return { dispositions: [], final_findings: [], coverage_gaps: [], escalation_decision: 'nothing open', judge_verdict: 'no-blocking-findings', limitations: [] }
  }
  if (sc.reviews && opts.label in sc.reviews) return structuredClone(sc.reviews[opts.label])
  return emptyReview(opts.label)
}
const parallel = fns => Promise.all(fns.map(f => f()))
const phase = () => {}
const log = m => logs.push(String(m))

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor
const run = new AsyncFunction('args', 'agent', 'parallel', 'phase', 'log', src)
const result = await run(sc.args, agent, parallel, phase, log)
process.stdout.write(JSON.stringify({ result, calls, logs }))
