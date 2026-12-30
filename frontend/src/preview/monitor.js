// Runs inside the sandboxed iframe, before the generated app. Plain JS, injected as text.
(() => {
  const MAX_ERRORS = 20
  const QUOTA = 256 * 1024
  const post = message => window.parent.postMessage({ source: 'atoms-app', ...message }, '*')

  const read = (object, key) => {
    try {
      const value = object[key]
      return typeof value === 'string' ? value : ''
    } catch {
      return ''
    }
  }
  const describe = value => {
    if (value === null || typeof value !== 'object') return String(value)
    try {
      return JSON.stringify(value) ?? String(value)
    } catch {
      return Object.prototype.toString.call(value)
    }
  }

  let count = 0
  const reportError = (error, fallback) => {
    if (++count > MAX_ERRORS) return
    const known = error !== null && typeof error === 'object' && read(error, 'message') !== ''
    post({
      type: 'error',
      name: ((known && read(error, 'name')) || 'Error').slice(0, 100),
      message: (known ? read(error, 'message') : (fallback ?? describe(error))).slice(0, 1000),
      stack: (known ? read(error, 'stack') : '').slice(0, 3000),
    })
  }

  window.__reportError = error => reportError(error)
  window.__reportLoaded = () => {
    // Give the first effects a moment to fill in content before judging the page blank.
    setTimeout(() => {
      const root = document.getElementById('root')
      post({ type: 'loaded', empty: root.childElementCount === 0 && root.textContent.trim() === '' })
    }, 300)
  }
  window.addEventListener('error', event => {
    if (/^ResizeObserver loop/.test(event.message)) return
    if (event.error === undefined || event.error === null) {
      if (event.message) reportError(null, event.message)
      return
    }
    reportError(event.error)
  })
  window.addEventListener('unhandledrejection', event => reportError(event.reason))

  // Browsers offer this only on HTTPS pages, but generated apps often use it.
  if (!window.crypto.randomUUID)
    window.crypto.randomUUID = () => {
      const bytes = window.crypto.getRandomValues(new Uint8Array(16))
      bytes[6] = (bytes[6] & 0x0f) | 0x40
      bytes[8] = (bytes[8] & 0x3f) | 0x80
      const hex = Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
      return hex.replace(/^(.{8})(.{4})(.{4})(.{4})/, '$1-$2-$3-$4-')
    }

  // A sandboxed page has no storage of its own, so provide one the parent page can save.
  const createStorage = (initial, onChange) => {
    const data = new Map(Object.entries(initial))
    const methods = {
      getItem: key => data.get(String(key)) ?? null,
      setItem: (key, value) => {
        key = String(key)
        value = String(value)
        let size = key.length + value.length
        for (const [k, v] of data) if (k !== key) size += k.length + v.length
        if (size > QUOTA) throw new DOMException('The quota has been exceeded.', 'QuotaExceededError')
        data.set(key, value)
        onChange(data)
      },
      removeItem: key => {
        if (data.delete(String(key))) onChange(data)
      },
      clear: () => {
        data.clear()
        onChange(data)
      },
      key: index => [...data.keys()][index] ?? null,
    }
    return new Proxy({}, {
      get: (_, key) => {
        if (key === 'length') return data.size
        if (Object.hasOwn(methods, key)) return methods[key]
        return typeof key === 'string' ? data.get(key) : undefined
      },
      set: (_, key, value) => (methods.setItem(key, value), true),
      deleteProperty: (_, key) => (methods.removeItem(key), true),
      has: (_, key) => key in methods || data.has(key),
      ownKeys: () => [...data.keys()],
      getOwnPropertyDescriptor: (_, key) =>
        data.has(key) ? { value: data.get(key), enumerable: true, configurable: true, writable: true } : undefined,
    })
  }

  let timer
  const save = data => {
    clearTimeout(timer)
    timer = setTimeout(() => post({ type: 'storage', data: Object.fromEntries(data) }), 100)
  }
  Object.defineProperty(window, 'localStorage', { value: createStorage(window.__APP_DATA__ ?? {}, save) })
  Object.defineProperty(window, 'sessionStorage', { value: createStorage({}, () => {}) })
})()
