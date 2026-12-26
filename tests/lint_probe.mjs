// The Desktop half's lint on the sources in a JSON file: prints one JSON list of [rule, line] pairs
// per source and the seconds it took. usage: node tests/lint_probe.mjs <sources.json>
import fs from 'fs'
import { installBrowser, loadPlugin } from './desktop_harness.mjs'

installBrowser()
const p = await loadPlugin(['lintSource'])

for (const source of JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))) {
  const started = performance.now()
  const findings = p.lintSource(source).map(f => [f.rule, f.line])
  console.log(JSON.stringify({ findings, seconds: (performance.now() - started) / 1000 }))
}
