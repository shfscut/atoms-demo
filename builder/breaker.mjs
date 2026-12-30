// Damages an app on purpose for the "break it" demo. It edits the text in place, so only the damage changes.
import { pathToFileURL } from 'node:url'
import traverseModule from '@babel/traverse'
import { parseSource } from './loop-guard.mjs'

const traverse = traverseModule.default ?? traverseModule
const replace = (source, start, end, text) => source.slice(0, start) + text + source.slice(end)

/** Finds the function that renders the default export, looking through variables and memo(...). */
function findComponent(program) {
  const bindings = new Map()
  let found
  for (const statement of program.body) {
    const declaration = statement.type.startsWith('Export') ? statement.declaration : statement
    if (declaration?.type === 'FunctionDeclaration' && declaration.id) bindings.set(declaration.id.name, declaration)
    if (declaration?.type === 'VariableDeclaration')
      for (const { id, init } of declaration.declarations) if (id.type === 'Identifier') bindings.set(id.name, init)
    if (statement.type === 'ExportDefaultDeclaration') found = statement.declaration
    if (statement.type === 'ExportNamedDeclaration' && !statement.source)
      found = statement.specifiers.find(s => (s.exported.name ?? s.exported.value) === 'default')?.local ?? found
  }
  for (let depth = 0; found && depth < 10; depth++) {
    if (/^(FunctionDeclaration|FunctionExpression|ArrowFunctionExpression)$/.test(found.type)) return found
    if (found.type === 'Identifier') found = bindings.get(found.name)
    else if (found.type === 'CallExpression') found = found.arguments[0]
    else return null
  }
  return null
}

/** Drops the import of a hook that the component calls, which fails on the first render. */
function dropHook(source, ast, component) {
  const called = new Set()
  traverse(ast, {
    CallExpression(path) {
      const { callee } = path.node
      if (callee.type === 'Identifier' && path.getFunctionParent()?.node === component) called.add(callee.name)
    },
  })
  const candidates = ast.program.body
    .filter(n => n.type === 'ImportDeclaration' && n.source.value === 'react')
    .flatMap(declaration => declaration.specifiers.map(specifier => ({ declaration, specifier })))
    .filter(({ specifier: s }) => s.type === 'ImportSpecifier' && /^use[A-Z]/.test(s.imported.name) && called.has(s.local.name))
  const target = candidates.find(c => c.specifier.imported.name === 'useState') ?? candidates[0]
  if (!target) return null

  const { declaration, specifier } = target
  const text = node => source.slice(node.start, node.end)
  const others = declaration.specifiers.filter(s => s !== specifier)
  const named = others.filter(s => s.type === 'ImportSpecifier').map(text)
  const parts = others.filter(s => s.type !== 'ImportSpecifier').map(text)
  if (named.length) parts.push(`{ ${named.join(', ')} }`)
  if (parts.length) return replace(source, declaration.start, declaration.end, `import ${parts.join(', ')} from 'react'`)
  return replace(source, declaration.start, declaration.end, '').replace(/^\n/, '')
}

function readUndefined(source, component) {
  const statement = '(undefined as any).view.toString()'
  const { body } = component
  if (body.type === 'BlockStatement') return replace(source, body.start + 1, body.start + 1, `\n  ${statement}\n`)
  const start = body.extra?.parenStart ?? body.start
  return replace(source, start, component.end, `{\n  ${statement}\n  return ${source.slice(start, component.end)}\n}`)
}

/** Returns the damaged source of App.tsx, or null if this strategy does not fit it. */
export function breakApp(source, strategy) {
  let ast
  try { ast = parseSource(source, '/src/App.tsx') } catch { return null }
  const component = findComponent(ast.program)
  if (!component) return null
  return strategy === 'hook' ? dropHook(source, ast, component) : readUndefined(source, component)
}

// As a program: reads {source, strategy} on stdin and prints {source}.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  let input = ''
  for await (const chunk of process.stdin) input += chunk
  const { source, strategy } = JSON.parse(input)
  process.stdout.write(JSON.stringify({ source: breakApp(source, strategy) }))
}
