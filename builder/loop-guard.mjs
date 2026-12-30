import { parse } from '@babel/parser'
import traverseModule from '@babel/traverse'
import generateModule from '@babel/generator'
import * as t from '@babel/types'

const traverse = traverseModule.default ?? traverseModule
const generate = generateModule.default ?? generateModule
const MAX_ITERATIONS = 1_000_000

export function parseSource(code, filename) {
  const plugins = ['typescript']
  if (!filename.endsWith('.ts')) plugins.push('jsx')
  return parse(code, { sourceType: 'module', plugins })
}

/** Makes every loop throw after MAX_ITERATIONS, so a runaway loop cannot freeze the page. */
export function guardLoops(code, filename) {
  const ast = parseSource(code, filename)
  traverse(ast, {
    Loop(path) {
      const counter = path.scope.generateUidIdentifier('loop')
      const check = t.ifStatement(
        t.binaryExpression('>', t.updateExpression('++', t.cloneNode(counter), true), t.numericLiteral(MAX_ITERATIONS)),
        t.throwStatement(t.newExpression(t.identifier('Error'), [t.stringLiteral('循环次数过多，可能是死循环')])),
      )
      const { body } = path.node
      if (t.isBlockStatement(body)) body.body.unshift(check)
      else path.node.body = t.blockStatement(t.isEmptyStatement(body) ? [check] : [check, body])
      // A label must stay attached to its loop, so declare the counter outside the label.
      let target = path
      while (target.parentPath.isLabeledStatement()) target = target.parentPath
      target.insertBefore(t.variableDeclaration('let', [t.variableDeclarator(counter, t.numericLiteral(0))]))
    },
  })
  return generate(ast, { jsescOption: { minimal: true } }).code
}
