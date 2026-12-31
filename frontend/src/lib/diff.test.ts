import { expect, test } from 'vitest'
import { compareFiles, diffRows, fileTree } from './diff'

test('files are marked as added, removed or changed', () => {
  const before = { '/src/App.tsx': 'a', '/src/old.ts': 'x', '/src/same.ts': 's', '/SPEC.md': '1' }
  const after = { '/src/App.tsx': 'b', '/src/new.ts': 'n', '/src/same.ts': 's', '/SPEC.md': '2' }
  expect(compareFiles(before, after)).toEqual([
    { path: '/src/App.tsx', state: 'changed' },
    { path: '/src/new.ts', state: 'added' },
    { path: '/src/old.ts', state: 'removed' },
    { path: '/src/same.ts', state: 'same' },
  ])
  expect(compareFiles(null, after).map(f => f.state)).toEqual(['same', 'same', 'same'])
})

test('rows keep unchanged lines and mark the others', () => {
  expect(diffRows('a\nb\nc\n', 'a\nB\nc\n')).toEqual([
    { mark: ' ', text: 'a' },
    { mark: '-', text: 'b' },
    { mark: '+', text: 'B' },
    { mark: ' ', text: 'c' },
  ])
  expect(diffRows('', 'a\n\nb')).toEqual([
    { mark: '+', text: 'a' },
    { mark: '+', text: '' },
    { mark: '+', text: 'b' },
  ])
  expect(diffRows('a\n', 'a')).toEqual([{ mark: ' ', text: 'a' }])
})

test('files are arranged in folders, which come first', () => {
  const files = compareFiles(
    { '/src/App.tsx': 'a', '/src/ui/form/Input.tsx': 'i' },
    { '/src/App.tsx': 'a', '/src/ui/form/Input.tsx': 'j', '/src/ui/Card.tsx': 'c', '/src/z.ts': 'z' },
  )
  const outline = (nodes: ReturnType<typeof fileTree>): unknown[] =>
    nodes.map(n => (n.children ? [n.name, n.state, outline(n.children)] : [n.name, n.state]))
  expect(outline(fileTree(files))).toEqual([
    ['src', 'changed', [
      ['ui', 'changed', [['form', 'changed', [['Input.tsx', 'changed']]], ['Card.tsx', 'added']]],
      ['App.tsx', 'same'],
      ['z.ts', 'added'],
    ]],
  ])
})
