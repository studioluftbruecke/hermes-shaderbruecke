// Run JavaScript patterns over texts: one JSON line {pattern, seconds} with the slowest text of each.
// usage: node tests/regex_probe.mjs <jobs.json>   ([{pattern, flags, texts}])
import fs from 'fs'

for (const { pattern, flags, texts } of JSON.parse(fs.readFileSync(process.argv[2], 'utf8'))) {
  const regex = new RegExp(pattern, flags.includes('g') ? flags : `${flags}g`)
  let seconds = 0
  for (const text of texts) {
    let best = Infinity
    for (let run = 0; run < 3 && best > 0.05; run += 1) {
      const started = process.cpuUsage()
      for (const match of text.matchAll(regex)) if (!match) break
      best = Math.min(best, process.cpuUsage(started).user / 1e6)
    }
    seconds = Math.max(seconds, best)
    if (seconds > 1) break
  }
  console.log(JSON.stringify({ pattern, seconds }))
}
