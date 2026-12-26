// The WebGL player and the chat card's autoplay rule, run in node against desktop/plugin.js.
//
// usage: node tests/test_desktop_player.mjs   (prints one JSON line per case, exits 1 on a failure)
//
// A fake WebGL2 context counts contexts, compiles, deletions and draws, so the cases see what the
// player asks of the GPU: a lint error takes no context, every failure path gives its context
// back, stop() releases everything, a lost context is reported as lost, reduced motion and
// autoplay:false draw one still frame. The card cases render ShaderCanvas with a small hooks
// runner and check that a card starts by itself only when the server says that the version may.
import {
  check, equal, fakeCanvas, finish, frames, gpu, installBrowser, loadPlugin, motion, renderComponent, resetGpu
} from './desktop_harness.mjs'

installBrowser()
globalThis.__sbSdk = { TOOL_MEDIA_RENDERER_AREA: 'transcript.toolMedia', useQueryClient: () => ({}), useQuery: () => ({}) }
const p = await loadPlugin(['createShaderPlayer', 'ShaderCanvas', 'playGate', 'cardMeta', 'SliderRow', 'Stage', 'TileLive', 'LivePlayer', 'LabEditor'])
/** The server's answer about the card's version: may it play with the values it has now? */
const answers = given => p.setApi({ rest: async () => ({ targets: [], tuned_values: {}, ...given }) })
answers({ autoplay: true })

const GOOD = 'void mainImage(out vec4 c, in vec2 p) { c = vec4(p.x / iResolution.x, 0.0, 0.0, 1.0); }'
const HANG = 'void mainImage(out vec4 c, in vec2 p) { while (true) { } c = vec4(1.0); }'

await check('a lint error never asks for a WebGL context', () => {
  resetGpu()
  const phases = []
  p.createShaderPlayer(fakeCanvas(), { source: HANG, onState: s => phases.push(s.phase) })
  equal([gpu.getContext, phases[0]], [0, 'lint'], 'context and phase')
})

await check('20 failed compiles each give their own context back', () => {
  resetGpu()
  const phases = []
  for (let i = 0; i < 20; i += 1) {
    p.createShaderPlayer(fakeCanvas({ failCompile: true }), { source: GOOD, onState: s => phases.push(s.phase) })
  }
  equal([gpu.loseContext, [...new Set(phases)]], [20, ['error']], 'lost contexts and phases')
})

await check('a link failure deletes the program and gives the context back', () => {
  resetGpu()
  const phases = []
  p.createShaderPlayer(fakeCanvas({ failLink: true }), { source: GOOD, onState: s => phases.push(s.phase) })
  equal([gpu.loseContext, gpu.deleteProgram, phases[0]], [1, 1, 'error'], 'link failure')
})

await check('stop() gives the context back, removes its listeners and leaves no frame queued', () => {
  resetGpu()
  const canvas = fakeCanvas()
  const control = p.createShaderPlayer(canvas, { source: GOOD })
  const before = canvas.listenerCount()
  control.stop()
  equal([before > 0, canvas.listenerCount(), gpu.loseContext, frames.queue.length], [true, 0, 1, 0], 'after stop')
})

await check('a canvas whose context is already lost reports lost, not a compile error', () => {
  resetGpu()
  const phases = []
  p.createShaderPlayer(fakeCanvas({ lostAtStart: true }), { source: GOOD, onState: s => phases.push(s.phase) })
  equal([phases[0], gpu.compile], ['lost', 0], 'lost at start')
})

await check('webglcontextlost stops the loop; play() afterwards does nothing', () => {
  resetGpu()
  const phases = []
  const canvas = fakeCanvas()
  const control = p.createShaderPlayer(canvas, { source: GOOD, onState: s => phases.push(s.phase) })
  canvas.dispatch('webglcontextlost')
  control.play()
  equal([phases.includes('lost'), phases[phases.length - 1], frames.queue.length], [true, 'lost', 0], 'lost')
})

await check('reduced motion: one still frame at t = 1 s, no loop until play()', () => {
  resetGpu()
  motion.reduced = true
  const phases = []
  const control = p.createShaderPlayer(fakeCanvas(), { source: GOOD, onState: s => phases.push(s.phase) })
  const still = [phases[0], gpu.draws, frames.queue.length, control.time()]
  control.play()
  equal([...still, frames.queue.length], ['still', 1, 0, 1, 1], 'still then one frame')
})

await check('autoplay: false holds a still frame like reduced motion', () => {
  resetGpu()
  const phases = []
  p.createShaderPlayer(fakeCanvas(), { source: GOOD, autoplay: false, onState: s => phases.push(s.phase) })
  equal([phases[0], frames.queue.length], ['still', 0], 'held')
})

// ---- the chat card ------------------------------------------------------------------------------

const dataUrl = `data:text/plain;base64,${Buffer.from(GOOD).toString('base64')}`
const PASSED = { verdict: 'none', method: 2 }
const renderResult = flash => JSON.stringify({
  success: true, id: 'strobe', version: 1, name: 'strobe', sliders: [], tuned_values: {},
  checks: flash === undefined ? { status: 'ok' } : { status: 'ok', flat: false, flash },
  media: 'MEDIA:/data/shader.frag'
})

async function card(result, toolName = 'shader_render') {
  resetGpu()
  const words = await renderComponent(p.ShaderCanvas, {
    file: { name: 'shader.frag', resolveUrl: async () => dataUrl },
    toolName, args: toolName === 'shader_render' ? { source: GOOD, name: 'strobe' } : { action: 'play', id: 'strobe' },
    result, fallback: { type: 'fallback' }, sessionId: 's1'
  }, fakeCanvas())
  return { words: [...new Set(words)], loop: frames.queue.length > 0 }
}

await check('the card plays by itself when the server says the version may', async () => {
  for (const tool of ['shader_render', 'shader_library']) {
    const seen = await card(renderResult(PASSED), tool)
    equal([seen.words.includes('Live'), seen.loop], [true, true], `${tool}: ${JSON.stringify(seen)}`)
  }
})

await check('the card holds a still frame when the server says no, whatever its transcript says', async () => {
  answers({ autoplay: false })
  const seen = await card(renderResult(PASSED))
  answers({ autoplay: true })
  equal([seen.words.includes('Live'), seen.loop, seen.words.includes('Still frame')], [false, false, true], JSON.stringify(seen))
  equal(p.playGate({ autoplay: false, flash: 'warn' }).word, 'May flash', 'page gate')
})

await check('the card holds when the server fails, never answers, is older, or the result names no shader', async () => {
  const servers = [async () => { throw new Error('500: down') }, () => new Promise(() => {}), async () => ({ targets: [], tuned_values: {} })]
  for (const rest of servers) {
    p.setApi({ rest })
    const seen = await card(renderResult(PASSED))
    equal([seen.loop, seen.words.includes('Still frame')], [false, true], `${rest}: ${JSON.stringify(seen)}`)
  }
  answers({ autoplay: true })
  const nameless = await card(JSON.stringify({ ...JSON.parse(renderResult(PASSED)), id: '' }))
  equal(nameless.loop, false, 'no id')
})

/** The slider values a fake canvas is sent, in order. */
function watched(name) {
  const canvas = fakeCanvas()
  const gl = canvas.getContext()
  const sent = []
  gl.uniform1f = (location, value) => { if (location && location.name === name) sent.push(value) }
  return { canvas, sent }
}

const SPEED = { name: 'speed', min: 0, max: 12, default: 0.3, step: 0.1, label: 'Speed' }
const speedCard = { file: { name: 'shader.frag', resolveUrl: async () => dataUrl }, toolName: 'shader_render',
  args: { source: GOOD, name: 's' }, fallback: null, sessionId: 'x',
  result: { success: true, id: 's', version: 1, sliders: [SPEED], tuned_values: {}, checks: { status: 'ok', flash: PASSED } } }

await check('a chat reopened after a strobing value was saved shows it still', async () => {
  resetGpu()
  const { canvas, sent } = watched('speed')
  answers({ autoplay: false, tuned_values: { speed: 8 }, sliders: [SPEED] })
  const words = await renderComponent(p.ShaderCanvas, speedCard, canvas)
  equal([frames.queue.length, words.includes('Live'), sent.at(-1)], [0, false, 8], JSON.stringify(words))
})

await check('the card starts only after it has the values the answer is about', async () => {
  resetGpu()
  const { canvas, sent } = watched('speed')
  let started = null
  const request = globalThis.requestAnimationFrame
  globalThis.requestAnimationFrame = fn => { started = started === null ? sent.at(-1) : started; return request(fn) }
  p.setApi({ rest: () => new Promise(resolve => setTimeout(() => resolve({ targets: [], autoplay: true, tuned_values: { speed: 2 } }), 20)) })
  await renderComponent(p.ShaderCanvas, speedCard, canvas, () => new Promise(resolve => setTimeout(resolve, 40)))
  globalThis.requestAnimationFrame = request
  equal([started, frames.queue.length], [2, 1], JSON.stringify(sent))
})

await check('a slider moved before the answer arrives keeps the card still', async () => {
  resetGpu()
  let answer = null
  p.setApi({ rest: (route, options) => (options ? Promise.resolve({}) : new Promise(resolve => { answer = resolve })) })
  await renderComponent(p.ShaderCanvas, speedCard, fakeCanvas(), async tree => {
    elements(tree, p.SliderRow)[0].props.onChange('speed', 8)
    answer({ targets: [], autoplay: true, tuned_values: {} })
    await new Promise(resolve => setTimeout(resolve, 10))
  })
  equal(frames.queue.length, 0, 'loop')
})

await check('a person who paused the card before the answer keeps it paused', async () => {
  resetGpu()
  let answer = null
  p.setApi({ rest: () => new Promise(resolve => { answer = resolve }) })
  await renderComponent(p.ShaderCanvas, speedCard, fakeCanvas(), async tree => {
    const button = () => elements(tree, 'button').find(b => ['Play', 'Pause'].includes(b.props['aria-label']))
    button().props.onClick()
    button().props.onClick()
    answer({ targets: [], autoplay: true, tuned_values: {} })
    await new Promise(resolve => setTimeout(resolve, 10))
  })
  equal(frames.queue.length, 0, 'loop')
  answers({ autoplay: true })
})

await check('under reduced motion even a card that may play shows a still frame', async () => {
  resetGpu()
  motion.reduced = true
  const words = await renderComponent(p.ShaderCanvas, speedCard, fakeCanvas())
  motion.reduced = false
  equal([words.includes('Still frame'), words.includes('Live'), frames.queue.length], [true, false, 0], JSON.stringify(words))
})

// ---- the page's stage, tiles and the Lab --------------------------------------------------------

const passedDoc = { id: 's', version: 1, source: GOOD, sliders: [SPEED], effectiveValues: { speed: 0.3 }, autoplay: true, checks: { flash: 'none' } }
const uncheckedDoc = { ...passedDoc, effectiveValues: { speed: 8 }, autoplay: false, checks: { flash: null } }

/** The stage's own `autoplay` after each document it is given in turn. */
async function stagePlays(...docs) {
  const seen = []
  const props = { doc: docs[0], label: 's', values: {}, controlRef: { current: null } }
  await renderComponent(given => p.Stage(given), props, fakeCanvas(), async (tree, again) => {
    seen.push(elements(tree, p.LivePlayer)[0].props.autoplay)
    for (const doc of docs.slice(1)) seen.push(elements(await again({ ...props, doc }), p.LivePlayer)[0].props.autoplay)
  })
  return seen
}

await check('a playing sheet goes on while a moved slider waits for its check, and stops on a flash risk', async () => {
  equal(await stagePlays(passedDoc, uncheckedDoc, passedDoc), [true, true, true], 'while tuning')
  equal(await stagePlays(passedDoc, uncheckedDoc, { ...uncheckedDoc, checks: { flash: 'block' } }), [true, true, false], 'risk found')
  equal(await stagePlays(uncheckedDoc), [false], 'opened with an unchecked value')
  equal(await stagePlays(uncheckedDoc, passedDoc), [false, true], 'checked meanwhile')
})

await check('a tile plays only when the version it loaded may, not when an older row said so', () => {
  const row = { id: 's', version: 1, autoplay: true }
  const tile = doc => { globalThis.__sbSdk.useQuery = () => ({ data: doc }); return p.TileLive({ row }) }
  equal([Boolean(tile(passedDoc)), tile(uncheckedDoc)], [true, null], 'tile')
})

await check('the Lab plays the saved text by itself only when its own slider values were the checked ones', async () => {
  const gate = async latest => {
    const detail = { row: { id: 's', name: 's' }, latest, versions: [], forks: [] }
    globalThis.__sbSdk.useQuery = () => ({ data: detail })
    let found = 'no stage'
    await renderComponent(p.LabEditor, { id: 's' }, fakeCanvas(), async (tree, again) => {
      await new Promise(resolve => setTimeout(resolve, 350))          // the recompile delay
      found = elements(await again({ id: 's' }), p.Stage)[0].props.gate
    })
    return found && found.level
  }
  const text = `// @slider speed 0.0..12.0 = 8.0 step 0.1\n${GOOD}`
  const saved = { ...passedDoc, source: text, sliders: [{ ...SPEED, default: 8 }] }
  equal([await gate({ ...saved, effectiveValues: { speed: 8 } }), await gate({ ...saved, effectiveValues: { speed: 0.3 } })],
    [null, 'unchecked'], 'gate')
})

await check('Delete or Backspace on a focused slider resets that one slider', () => {
  const resets = []
  const slider = { name: 'glow', min: 0, max: 2, default: 0.8, step: 0.01, label: 'Glow' }
  const row = p.SliderRow({ slider, value: 1.4, onChange() {}, onBlur() {}, onReset: () => resets.push('glow') })
  const input = row.props.children.find(child => child && child.type === 'input')
  let prevented = 0
  for (const key of ['Delete', 'Backspace', 'ArrowLeft']) {
    input.props.onKeyDown({ key, preventDefault: () => { prevented += 1 } })
  }
  equal([resets, prevented], [['glow', 'glow'], 2], 'resets')
  equal(input.props['aria-keyshortcuts'], 'Delete', 'announced shortcut')
})

/** Every element of `type` in a rendered tree. */
function elements(node, type, found = []) {
  if (Array.isArray(node)) node.forEach(child => elements(child, type, found))
  else if (node && typeof node === 'object') {
    if (node.type === type) found.push(node)
    if (node.props) elements(node.props.children, type, found)
  }
  return found
}

await check('a saved slider value makes the card ask again which exports still fit', async () => {
  const calls = []
  let tuned = false
  p.setApi({ rest: async (route, options) => {
    calls.push(`${(options && options.method) || 'GET'} ${route}`)
    if (route.includes('/slider_values')) { tuned = true; return {} }
    return { autoplay: true, targets: [{ id: 'three', label: 'three.js', main_file: 'SkyMaterial.js', exported: !tuned, proof: tuned ? null : { verdict: 'match', why: '' } }], tuned_values: {} }
  } })
  const said = []
  const slider = { name: 'glow', min: 0, max: 1, default: 0.4, step: 0.01 }
  await renderComponent(p.ShaderCanvas, {
    file: { name: 'shader.frag', resolveUrl: async () => dataUrl }, toolName: 'shader_render', args: { source: GOOD, name: 'sky' },
    result: { success: true, id: 'sky', version: 1, sliders: [slider], tuned_values: {}, checks: { status: 'ok', flash: PASSED } },
    fallback: { type: 'fallback' }, sessionId: 's1'
  }, fakeCanvas(), async tree => {
    const row = elements(tree, p.SliderRow)[0]
    row.props.onReset()
    await new Promise(resolve => setTimeout(resolve, 30))
    said.push(...calls)
  })
  const saved = said.indexOf('POST /shaders/sky/slider_values?version=1')
  equal([saved >= 0, said.slice(saved + 1).includes('GET /shaders/sky/targets?version=1')], [true, true], JSON.stringify(said))
  answers({ autoplay: true })
})

finish()
