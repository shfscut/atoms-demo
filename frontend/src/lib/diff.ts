import { diffLines } from 'diff'

type Files = Record<string, string>
export interface FileChange { path: string; state: 'same' | 'added' | 'removed' | 'changed' }
export interface Row { mark: ' ' | '+' | '-'; text: string }

/** Lists the code files of a version, and with an earlier version also what happened to each. */
export function compareFiles(before: Files | null, after: Files): FileChange[] {
  const old = before ?? after
  const paths = new Set([...Object.keys(old), ...Object.keys(after)].filter(p => p.startsWith('/src/')))
  return [...paths].sort().map(path => {
    const state = !(path in old) ? 'added' : !(path in after) ? 'removed' : old[path] === after[path] ? 'same' : 'changed'
    return { path, state }
  })
}

const lines = (text: string) => text.replace(/\n$/, '').split('\n')
// A missing newline at the end of a file is not worth showing.
const ended = (text: string) => (text && !text.endsWith('\n') ? `${text}\n` : text)

export function diffRows(before: string, after: string): Row[] {
  return diffLines(ended(before), ended(after)).flatMap(part => {
    const mark = part.added ? '+' : part.removed ? '-' : ' '
    return lines(part.value).map((text): Row => ({ mark, text }))
  })
}

export interface TreeNode { name: string; path: string; state: FileChange['state']; children?: TreeNode[] }

/** Arranges files in folders, folders first. A folder counts as changed if anything in it did. */
export function fileTree(files: FileChange[]): TreeNode[] {
  const root: TreeNode[] = []
  for (const { path, state } of files) {
    let level = root
    const names = path.split('/').slice(1)
    names.forEach((name, i) => {
      const here = `/${names.slice(0, i + 1).join('/')}`
      if (i === names.length - 1) return void level.push({ name, path, state })
      let folder = level.find(n => n.children && n.path === here)
      if (!folder) level.push((folder = { name, path: here, state: 'same', children: [] }))
      if (state !== 'same') folder.state = 'changed'
      level = folder.children!
    })
  }
  const sort = (nodes: TreeNode[]): TreeNode[] =>
    nodes
      .map(n => (n.children ? { ...n, children: sort(n.children) } : n))
      .sort((a, b) => Number(!a.children) - Number(!b.children) || a.name.localeCompare(b.name))
  return sort(root)
}
