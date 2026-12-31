import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'
import { highlight } from './highlight'

const examples = ['mortgage', 'snake', 'todo'].map(
  key => JSON.parse(readFileSync(`../examples/${key}.json`, 'utf8')).files as Record<string, string>,
)

test('colouring never changes the code', () => {
  for (const files of examples)
    for (const [path, code] of Object.entries(files))
      expect(highlight(code, path).map(line => line.map(s => s.text).join('')).join('\n'), path).toBe(code)
})

test('typescript is coloured, unknown files are not', () => {
  const tones = Object.fromEntries(highlight("const a: string = 'x' // hi", '/src/a.ts')[0].map(s => [s.text.trim(), s.tone]))
  expect(tones).toMatchObject({ const: 'text-code-keyword', "'x'": 'text-code-string', '// hi': 'text-muted-foreground italic' })
  expect(highlight('const a', '/SPEC.md')).toEqual([[{ text: 'const a', tone: '' }]])
})
