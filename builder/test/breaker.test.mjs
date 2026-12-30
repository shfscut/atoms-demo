import assert from 'node:assert/strict'
import { test } from 'node:test'
import { transform } from 'esbuild'
import { breakApp } from '../breaker.mjs'

/** Renders the default export with stand-ins for React and returns what was thrown. */
async function crash(source) {
  const { code } = await transform(source, { loader: 'tsx', format: 'cjs', jsx: 'automatic' })
  const react = { useState: v => [v, () => {}], useEffect: () => {}, memo: type => ({ type }), forwardRef: render => ({ render }), jsx: () => null, jsxs: () => null }
  const module = { exports: {} }
  new Function('module', 'exports', 'require', code)(module, module.exports, () => react)
  const app = module.exports.default
  const render = app.type ?? app.render ?? app
  try { render({}) } catch (error) { return error }
  return null
}

const BODY = `const [n] = useState(0); useEffect(() => {}, []); return <p>{n}</p>`

test('hook: removes the import but keeps the call and the other imports', async () => {
  const source = `import { useEffect, useState } from 'react'\nimport './a.css'\nexport default function App() { ${BODY} }`
  const broken = breakApp(source.replace("import './a.css'\n", ''), 'hook')
  assert.match(broken, /import \{ useEffect \} from ['"]react['"]/)
  assert.match(broken, /useState\(0\)/)
  const error = await crash(broken)
  assert.equal(error.name, 'ReferenceError')
  assert.match(error.message, /useState is not defined/)
  assert.match(breakApp(source, 'hook'), /import ['"]\.\/a\.css['"]/)
})

test('hook: works when it is the only import and with other hooks', async () => {
  const one = breakApp(`import { useEffect } from 'react'\nexport default () => { useEffect(() => {}); return null }`, 'hook')
  assert.equal((await crash(one)).name, 'ReferenceError')
})

test('hook: null when no imported hook is called during render', () => {
  for (const source of [
    `export default () => null`,
    `import { memo } from 'react'\nexport default memo(() => null)`,
    `import { useState } from 'react'\nexport default () => null`,
    `import React from 'react'\nexport default () => { React.useState(0); return null }`,
    `import { useState } from 'react'\nfunction Child() { useState(0); return null }\nexport default () => null`,
  ]) assert.equal(breakApp(source, 'hook'), null, source)
})

test('throw: every kind of default export fails to render', async () => {
  for (const source of [
    `export default function App() { return <p/> }`,
    `export default function () { return <p/> }`,
    `const App = () => <p/>\nexport default App`,
    `const App = function () { return <p/> }\nexport { App as default }`,
    `import { memo } from 'react'\nfunction App() { return <p/> }\nexport default memo(App)`,
    `import React from 'react'\nconst App = React.memo(() => <p/>)\nexport default App`.replace('React.memo', 'memo').replace("import React from 'react'", "import { memo } from 'react'"),
    `const App: React.FC = () => { return <p/> }\nexport default App`,
  ]) {
    const error = await crash(breakApp(source, 'throw'))
    assert.equal(error?.name, 'TypeError', source)
  }
})

test('throw: null when the component cannot be found', () => {
  for (const source of [`export { default } from './Game'`, `import App from './Game'\nexport default App`, `export default class extends C {}`, `not code (`])
    assert.equal(breakApp(source, 'throw'), null, source)
})

test('nothing in the result says it was done on purpose', () => {
  const source = `import { useState } from 'react'\nexport default function App() { ${BODY} }`
  for (const strategy of ['hook', 'throw']) assert.doesNotMatch(breakApp(source, strategy), /break|broken|inject|sabotage|故意|人为|弄坏/i)
})
