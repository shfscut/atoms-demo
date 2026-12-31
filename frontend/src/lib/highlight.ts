import { normalizeTokens, Prism } from 'prism-react-renderer'

export interface Span { text: string; tone: string }

const LANGUAGES: Record<string, string> = { ts: 'typescript', tsx: 'tsx', js: 'javascript', jsx: 'jsx', css: 'css', json: 'json' }

// The first match wins, so the more telling kinds come first.
const TONES: [string, string][] = [
  ['comment', 'text-muted-foreground italic'],
  ['plain-text', ''],
  ['string', 'text-code-string'],
  ['template-string', 'text-code-string'],
  ['attr-value', 'text-code-string'],
  ['number', 'text-code-value'],
  ['boolean', 'text-code-value'],
  ['keyword', 'text-code-keyword'],
  ['function', 'text-code-name'],
  ['class-name', 'text-code-type'],
  ['builtin', 'text-code-type'],
  ['attr-name', 'text-code-value'],
  ['property', 'text-code-value'],
  ['selector', 'text-code-name'],
  ['punctuation', 'text-muted-foreground'],
  ['tag', 'text-code-name'],
]

/** Splits code into lines of coloured pieces. The pieces of a line always add up to the line itself. */
export function highlight(code: string, path: string): Span[][] {
  const grammar = Prism.languages[LANGUAGES[path.split('.').at(-1) ?? ''] ?? '']
  if (!grammar) return code.split('\n').map(text => [{ text, tone: '' }])
  return normalizeTokens(Prism.tokenize(code, grammar)).map(line =>
    line.filter(t => !t.empty).map(({ types, content }) => ({
      text: content,
      tone: TONES.find(([type]) => types.includes(type))?.[1] ?? '',
    })),
  )
}
