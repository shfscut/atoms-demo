import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { transform } from 'esbuild'
import { guardLoops } from '../loop-guard.mjs'

const script = fileURLToPath(new URL('../build.mjs', import.meta.url))
const APP = 'export default function App(){return <p className="text-red-500">{"</script>"}</p>}'

function build(files, options = {}) {
  return new Promise((resolve, reject) => {
    const p = spawn(process.execPath, [script])
    let out = '', err = ''
    p.stdout.on('data', d => (out += d))
    p.stderr.on('data', d => (err += d))
    p.on('close', code => {
      if (code !== 0) return reject(new Error(`exit ${code}: ${err}`))
      resolve(JSON.parse(out))
    })
    p.stdin.end(JSON.stringify({ files, ...options }))
  })
}
const errorsOf = async files => {
  const r = await build(files)
  assert.equal(r.ok, false)
  return r.errors.join('\n')
}

test('bundles_app_with_tailwind', async () => {
  const r = await build({ '/src/App.tsx': APP, '/SPEC.md': '# spec' })
  assert.equal(r.ok, true, JSON.stringify(r.errors))
  assert.match(r.css, /\.text-red-500/)
  assert.ok(r.js.length > 1000)
  assert.ok(!r.js.includes('</script'))
})

test('includes_imported_css_and_icons', async () => {
  const r = await build({
    '/src/App.tsx': "import './a.css';import {Play} from 'lucide-react';export default () => <Play/>",
    '/src/a.css': '.mine{color:rebeccapurple}',
  })
  assert.equal(r.ok, true, JSON.stringify(r.errors))
  assert.match(r.css, /\.mine/)
})

test('rejects_unknown_dependency', async () => {
  const e = await errorsOf({ '/src/App.tsx': "import axios from 'axios';export default () => axios" })
  assert.match(e, /axios/)
  assert.match(e, /react, react-dom, lucide-react/)
})

test('rejects_path_escape', async () => {
  assert.match(await errorsOf({ '/src/App.tsx': APP, '/src/../../x.ts': '' }), /文件路径/)
  for (const target of ['../../../../../../../../etc/passwd', '/etc/passwd', '../../package.json'])
    assert.match(await errorsOf({ '/src/App.tsx': `import x from '${target}';export default () => x` }), /只能导入/)
})

test('rejects_build_config_files', async () => {
  assert.match(await errorsOf({ '/src/App.tsx': APP, '/src/tsconfig.json': '{}' }), /文件路径/)
})

test('rejects_css_directives', async () => {
  for (const d of ['@plugin "x"', '@config "x"', '@import "x"'])
    assert.match(await errorsOf({ '/src/App.tsx': APP, '/src/a.css': `${d};` }), /CSS 不能使用/)
})

test('missing_app_entry', async () => {
  assert.equal(await errorsOf({ '/src/Other.tsx': APP }), '缺少 /src/App.tsx')
  assert.equal(await errorsOf({ '/src/App.tsx': 'export const App = 1' }), '/src/App.tsx 必须有默认导出')
})

test('accepts_named_default_export', async () => {
  const r = await build({ '/src/App.tsx': 'const App = () => null; export { App as default }' })
  assert.equal(r.ok, true, JSON.stringify(r.errors))
})

test('reports_syntax_error_with_location', async () => {
  assert.match(await errorsOf({ '/src/App.tsx': 'export default function App( {' }), /\/src\/App\.tsx.*\d+/)
})

const run = async code => {
  const { code: js } = await transform(guardLoops(code, '/src/a.ts'), { loader: 'ts' })
  return vm.runInNewContext(js, {}, { timeout: 5000 })
}

test('guards_infinite_loop', async () => {
  for (const code of ['while(true){}', 'for(;;){}', 'do{}while(true)', 'while(true);', 'let i=0;for(;;)i++', 'if(1)while(true){}', 'a:while(true){b:while(true){continue a}}'])
    await assert.rejects(run(code), /循环次数过多/, code)
})

test('normal_loops_are_unchanged', async () => {
  assert.equal(await run('let n=0;for(let i=0;i<1000;i++)n+=i;n'), 499500)
  assert.equal(await run('let n=0;o:for(const a of [1,2]){for(const b of [1,2]){if(b===2)continue o;n+=a}}n'), 3)
  assert.equal(await run('let n=0;for(let i=0;i<1500;i++){for(let j=0;j<1500;j++)n++}n'), 2250000)
})

test('generated_node_modules_cannot_bypass_the_import_guard', async () => {
  const outside = fileURLToPath(new URL('../package.json', import.meta.url))
  assert.match(
    await errorsOf({
      '/src/App.tsx': "import d from './node_modules/x/leak.js'\nexport default () => <p>{d}</p>",
      '/src/node_modules/x/leak.js': `import d from ${JSON.stringify(outside)}\nexport default JSON.stringify(d)`,
    }),
    /文件路径不允许/,
  )
  assert.match(
    await errorsOf({ '/src/App.tsx': APP, '/src/Node_Modules/react.js': 'export default 1' }),
    /文件路径不允许/,
  )
})

test('reports_type_errors_with_location', async () => {
  const e = await errorsOf({
    '/src/App.tsx': "import { add } from './math'\nexport default function App() {\n  return <p>{add(1)}{missing}</p>\n}",
    '/src/math.ts': 'export const add = (a: number, b: number) => a + b',
  })
  assert.match(e, /^\/src\/App\.tsx:3: .*Expected 2 arguments/m)
  assert.match(e, /^\/src\/App\.tsx:3: .*missing/m)
})

test('type_check_accepts_ordinary_code', async () => {
  const r = await build({
    '/src/App.tsx': "import { useState } from 'react'\nimport { Play } from 'lucide-react'\nimport './a.css'\nimport data from './d.json'\nimport { twice } from './old.js'\nexport default function App() {\n  const [n, setN] = useState(0)\n  return <button onClick={() => setN(twice(n))}><Play/>{data.name}{n}</button>\n}",
    '/src/a.css': '.a{color:red}',
    '/src/d.json': '{"name":"x"}',
    '/src/old.js': 'export const twice = n => n * 2',
    '/TESTS.json': '{}',
  })
  assert.equal(r.ok, true, JSON.stringify(r.errors))
})

test('type_check_can_be_skipped', async () => {
  const r = await build({ '/src/App.tsx': 'export default function App() { return <p>{missing}</p> }' }, { types: false })
  assert.equal(r.ok, true, JSON.stringify(r.errors))
})

test('ready_made_examples_pass_the_type_check', async () => {
  const dir = new URL('../../examples/', import.meta.url)
  const results = await Promise.all(fs.readdirSync(dir).filter(n => n.endsWith('.json')).map(async name =>
    [name, await build(JSON.parse(fs.readFileSync(new URL(name, dir), 'utf8')).files)]))
  for (const [name, r] of results) assert.equal(r.ok, true, `${name}: ${r.errors?.join('\n')}`)
})
