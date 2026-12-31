// Reads {"files": {...}, "types": true} on stdin and prints {ok, js, css} or {ok: false, errors}.
// It only parses and bundles the generated source. It never executes it.
import { build } from 'esbuild'
import { execFile } from 'node:child_process'
import fs from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { promisify } from 'node:util'
import { fileURLToPath } from 'node:url'
import { guardLoops, parseSource } from './loop-guard.mjs'

const here = path.dirname(fileURLToPath(import.meta.url))
const ALLOWED = ['react', 'react-dom', 'lucide-react']
const ALLOWED_IMPORTS = new Set([...ALLOWED, 'react-dom/client', 'react/jsx-runtime', 'react/jsx-dev-runtime'])
const VALID_PATH = /^\/src\/(?:[\w-][\w.-]*\/)*[\w-][\w.-]*\.(?:tsx?|jsx?|css|json)$/
const CONFIG_FILES = new Set(['tsconfig.json', 'jsconfig.json', 'package.json'])

const ENTRY = `
import { useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import App from './src/App'
const report = (error: unknown) => (window as any).__reportError?.(error)
function Root() {
  useEffect(() => { (window as any).__reportLoaded?.() }, [])
  return <App />
}
createRoot(document.getElementById('root')!, { onUncaughtError: report, onCaughtError: report }).render(<Root />)
`

class SourceError extends Error {}

function checkFiles(files) {
  for (const [name, code] of Object.entries(files)) {
    if (!VALID_PATH.test(name) || /\/node_modules\//i.test(name) || CONFIG_FILES.has(path.posix.basename(name))) throw new SourceError(`文件路径不允许：${name}`)
    if (name.endsWith('.css')) {
      const found = code.replace(/\/\*[\s\S]*?\*\//g, '').match(/@(plugin|config|import)\b/i)
      if (found) throw new SourceError(`CSS 不能使用 ${found[0]}：${name}`)
    }
  }
  const app = files['/src/App.tsx']
  if (app === undefined) throw new SourceError('缺少 /src/App.tsx')
  let ast
  try { ast = parseSource(app, '/src/App.tsx') } catch (e) { throw new SourceError(`/src/App.tsx: ${e.message}`) }
  const hasDefault = ast.program.body.some(n =>
    n.type === 'ExportDefaultDeclaration' ||
    (n.type === 'ExportNamedDeclaration' && n.specifiers.some(s => (s.exported.name ?? s.exported.value) === 'default')))
  if (!hasDefault) throw new SourceError('/src/App.tsx 必须有默认导出')
}

const guard = root => ({
  name: 'guard',
  setup(b) {
    b.onResolve({ filter: /.*/ }, a => {
      if (a.kind === 'entry-point' || a.importer.startsWith(path.join(here, 'node_modules') + path.sep)) return
      if (a.kind === 'url-token') return /^(data:|https?:|#)/.test(a.path) ? { path: a.path, external: true } : undefined
      if (ALLOWED_IMPORTS.has(a.path)) return
      if (a.path.startsWith('.') && path.resolve(a.resolveDir, a.path).startsWith(path.join(root, 'src'))) return
      return { errors: [{ text: `只能导入 ${ALLOWED.join(', ')} 和 /src 下的相对路径，不能导入 "${a.path}"` }] }
    })
    b.onLoad({ filter: /\.[jt]sx?$/ }, async a => {
      if (!a.path.startsWith(path.join(root, 'src') + path.sep)) return
      const name = a.path.slice(root.length)
      const code = await fs.readFile(a.path, 'utf8')
      try {
        return { contents: guardLoops(code, name), loader: name.endsWith('.ts') ? 'ts' : 'tsx' }
      } catch (e) {
        return { errors: [{ text: `${name}: ${e.message}` }] }
      }
    })
  },
})

const TSCONFIG = {
  compilerOptions: {
    target: 'ES2023', lib: ['ES2023', 'DOM', 'DOM.Iterable'], module: 'ESNext', moduleResolution: 'bundler',
    jsx: 'react-jsx', strict: true, noImplicitAny: false, allowJs: true, resolveJsonModule: true,
    allowImportingTsExtensions: true, noEmit: true, skipLibCheck: true, types: ['react', 'react-dom'],
  },
  include: ['src', 'css.d.ts'],
}
const MAX_TYPE_ERRORS = 20

/** esbuild drops the types without looking at them, so mistakes such as a missing argument need a check of their own. */
async function checkTypes(root) {
  await fs.writeFile(path.join(root, 'tsconfig.json'), JSON.stringify(TSCONFIG))
  await fs.writeFile(path.join(root, 'css.d.ts'), "declare module '*.css'\n")
  await fs.symlink(path.join(here, 'node_modules'), path.join(root, 'node_modules'))
  const tsc = path.join(here, 'node_modules/typescript/bin/tsc')
  try {
    await promisify(execFile)(process.execPath, [tsc, '-p', root, '--pretty', 'false'], { cwd: root, maxBuffer: 10 * 1024 * 1024 })
  } catch (e) {
    // The details of an error are on indented lines below it.
    const found = [...(e.stdout ?? '').matchAll(/^(src\/.+?)\((\d+),\d+\): error (.*(?:\n[ \t]+.*)*)/gm)]
    if (!found.length) throw e
    throw new SourceError(found.slice(0, MAX_TYPE_ERRORS).map(([, file, line, text]) => `/${file}:${line}: ${text}`).join('\n'))
  }
}

async function bundle(files, types) {
  const root = await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(), 'app-')))
  try {
    for (const [name, code] of Object.entries(files)) {
      const target = path.join(root, name)
      await fs.mkdir(path.dirname(target), { recursive: true })
      await fs.writeFile(target, code)
    }
    await fs.writeFile(path.join(root, '__entry.tsx'), ENTRY)
    const result = await build({
      entryPoints: [path.join(root, '__entry.tsx')],
      outdir: path.join(root, 'out'),
      bundle: true, write: false, format: 'iife', charset: 'utf8', logLevel: 'silent',
      jsx: 'automatic', tsconfigRaw: '{}',
      // Development React gives readable error messages, which the repair step depends on.
      define: { 'process.env.NODE_ENV': '"development"' },
      minifySyntax: true, minifyWhitespace: true,
      nodePaths: [path.join(here, 'node_modules')],
      plugins: [guard(root)],
    })
    if (types) await checkTypes(root)
    const pick = ext => result.outputFiles.find(f => f.path.endsWith(ext))?.text ?? ''

    const input = path.join(root, 'tailwind.css')
    const theme = path.join(here, 'node_modules/tailwindcss/index.css')
    await fs.writeFile(input, `@import ${JSON.stringify(theme)} source(none);\n@source ${JSON.stringify(path.join(root, 'src'))};\n`)
    const cli = path.join(here, 'node_modules/.bin/tailwindcss')
    const { stdout } = await promisify(execFile)(cli, ['-i', input, '--minify'], { cwd: root, maxBuffer: 10 * 1024 * 1024 })
    return { ok: true, js: pick('.js'), css: stdout + pick('.css') }
  } finally {
    await fs.rm(root, { recursive: true, force: true })
  }
}

function describe(e) {
  if (e instanceof SourceError) return [e.message]
  if (!e.errors) return [`打包失败：${e.message}`]
  return e.errors.map(x => {
    const file = x.location?.file.split('/src/').at(-1)
    return x.location ? `/src/${file}:${x.location.line}: ${x.text}` : x.text
  })
}

let input = ''
for await (const chunk of process.stdin) input += chunk
let output
try {
  const { files: all, types = true } = JSON.parse(input)
  const { '/SPEC.md': _spec, '/TESTS.json': _tests, ...files } = all
  checkFiles(files)
  output = await bundle(files, types)
} catch (e) {
  output = { ok: false, errors: describe(e) }
}
process.stdout.write(JSON.stringify(output))
