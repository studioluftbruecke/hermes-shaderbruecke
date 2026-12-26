// Load exported React components in V8 and call them with stand-ins for react, three and fiber.
// Prints per component the slider value its material got by default and when the prop is set, or
// the error. usage: node tests/tsx_probe.mjs <path of the typescript package> <jobs.json>
import fs from 'fs'
import { createRequire } from 'module'
import path from 'path'
import { pathToFileURL } from 'url'

const ts = createRequire(import.meta.url)(process.argv[2])
const jobs = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))
const root = path.dirname(process.argv[3])
globalThis.__jsx = (type, props) => ({ type, props })

const STUBS = {
  react: 'export const useMemo = make => make()',
  '@react-three/fiber': `export const Canvas = 'fiber canvas', useFrame = run => run({ clock: { elapsedTime: 0 } })
export const useThree = pick => pick({ size: { width: 4, height: 3 } })`,
  three: `export class Vector3 { set() {} }
export class Vector4 {}
export class ShaderMaterial { constructor(options) { Object.assign(this, options); globalThis.lastMaterial = this } }
export const GLSL3 = 'GLSL3'`
}
for (const [name, text] of Object.entries(STUBS)) {
  const folder = path.join(root, 'node_modules', name)
  fs.mkdirSync(folder, { recursive: true })
  fs.writeFileSync(path.join(folder, 'package.json'), JSON.stringify({ name, type: 'module', exports: './index.js' }))
  fs.writeFileSync(path.join(folder, 'index.js'), text)
}

for (const [index, { component, slider, files }] of jobs.entries()) {
  const folder = path.join(root, `job-${index}`)
  fs.mkdirSync(folder)
  fs.writeFileSync(path.join(folder, 'package.json'), '{"type": "module"}')
  const answer = { component, slider }
  try {
    for (const [name, text] of Object.entries(files)) {
      const js = name.endsWith('.tsx')
        ? ts.transpileModule(text, { compilerOptions: { jsx: ts.JsxEmit.React, jsxFactory: '__jsx', target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext } }).outputText
        : text
      fs.writeFileSync(path.join(folder, name.replace('.tsx', '.js')), js)
    }
    const module = await import(pathToFileURL(path.join(folder, `${component}.js`)).href)
    const value = props => { module[`${component}Background`](props); return globalThis.lastMaterial.uniforms[slider].value }
    Object.assign(answer, { byDefault: value({}), set: value({ [slider]: 0.9 }), canvas: module[component]({}).type })
  } catch (error) {
    answer.error = String(error)
  }
  console.log(JSON.stringify(answer))
}
