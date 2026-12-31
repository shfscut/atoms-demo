// Runs inside the sandboxed iframe, after the monitor and before the generated app. Plain JS, injected as text.
// Carries out the steps in __TEST_STEPS__ like a visitor would, and reports the first one that fails.
(() => {
  const FIND_MS = 3000
  const START_MS = 5000
  const MAX_WAIT = 3000
  const steps = window.__TEST_STEPS__
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms))
  const fail = message => {
    throw new Error(message)
  }

  // Focus is imitated. Real focus would take the cursor away from what the visitor is typing on the page around us.
  let focused = null
  const active = () => (focused?.isConnected ? focused : document.body)
  const send = (element, Type, type, options = {}) =>
    element.dispatchEvent(new Type(type, { bubbles: true, cancelable: true, composed: true, view: window, ...options }))
  const focus = element => {
    const before = focused?.isConnected ? focused : null
    if (before === element) return
    focused = element
    if (before) {
      send(before, FocusEvent, 'blur', { bubbles: false, relatedTarget: element })
      send(before, FocusEvent, 'focusout', { relatedTarget: element })
    }
    if (element) {
      send(element, FocusEvent, 'focus', { bubbles: false, relatedTarget: before })
      send(element, FocusEvent, 'focusin', { relatedTarget: before })
    }
  }
  HTMLElement.prototype.focus = function () {
    if (!this.disabled) focus(this)
  }
  HTMLElement.prototype.blur = function () {
    if (focused === this) focus(null)
  }
  Object.defineProperty(document, 'activeElement', { get: active })
  document.hasFocus = () => true

  // What a visitor can read

  const clean = text => text.replace(/\s+/g, '').replace(/(\d)[,，](?=\d{3})/g, '$1').toLowerCase()
  const visible = element =>
    element.checkVisibility
      ? element.checkVisibility({ visibilityProperty: true, opacityProperty: true })
      : getComputedStyle(element).display !== 'none' && (!element.parentElement || visible(element.parentElement))
  const isField = element => /^(INPUT|TEXTAREA|SELECT)$/.test(element.tagName)
  const fieldText = (element, hints) => {
    if (element.tagName === 'SELECT') return element.selectedOptions[0]?.textContent ?? ''
    return /^(checkbox|radio|password|hidden|file)$/.test(element.type) ? '' : element.value || (hints ? element.placeholder : '')
  }
  /** The text below a node, by default with the hints of empty fields. Pieces that do not share a line are separated by "|". */
  const read = (node, hints = true) => {
    if (node.nodeType === Node.TEXT_NODE) return clean(node.data)
    if (node.nodeType !== Node.ELEMENT_NODE || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE)$/.test(node.tagName) || !visible(node)) return ''
    const text = isField(node) ? clean(fieldText(node, hints)) : [...node.childNodes].map(child => read(child, hints)).join('')
    return getComputedStyle(node).display === 'inline' && !isField(node) ? text : `|${text}|`
  }
  const joined = text => text.replaceAll('|', '')
  const contains = (node, wanted) => {
    const text = read(node)
    return text.includes(wanted) || joined(text).includes(wanted)
  }

  /** Whether the text has the wanted text. A number does not count as the end of a longer one: 20 is not in 120 or 1.20. */
  const mentions = (text, wanted) => {
    if (!/^\d/.test(wanted)) return text.includes(wanted)
    for (let at = text.indexOf(wanted); at >= 0; at = text.indexOf(wanted, at + 1)) if (!/[\d.]/.test(text[at - 1] ?? '')) return true
    return false
  }

  /** Labels for screen readers count too. An icon or a cell of a board often says what it is only there. */
  const labelled = wanted =>
    [...document.body.querySelectorAll('[aria-label],[alt]')].some(
      element => clean(element.getAttribute('aria-label') ?? element.alt ?? '').includes(wanted) && visible(element),
    )

  // Finding elements

  const names = element =>
    [
      element.getAttribute('aria-label'),
      ...(element.getAttribute('aria-labelledby') ?? '').split(/\s+/).map(id => id && document.getElementById(id)?.textContent),
      ...[...(element.labels ?? [])].map(label => label.textContent),
      isField(element) ? (/^(button|submit|reset)$/.test(element.type) ? element.value : '') : joined(read(element)),
      element.getAttribute('placeholder'),
      element.getAttribute('title'),
      element.getAttribute('alt'),
      element.getAttribute('name'),
    ].filter(Boolean).map(clean)

  /** How much text there is in the smallest area that holds both the element and the wanted text. */
  const distance = (element, wanted) => {
    for (let node = element; node && node !== document.documentElement; node = node.parentElement)
      if (contains(node, wanted)) return read(node).length
    return Infinity
  }
  const closest = (elements, wanted) => {
    let best = null
    let least = Infinity
    for (const element of elements) {
      const size = distance(element, wanted)
      if (size < least) [best, least] = [element, size]
    }
    return best
  }
  const pick = (elements, target, near, extraOf = (name, wanted) => name.length - wanted.length) => {
    const wanted = clean(target)
    const scored = elements.flatMap(element => {
      const fits = names(element).filter(name => name.includes(wanted))
      return fits.length ? [{ element, extra: Math.min(...fits.map(name => extraOf(name, wanted))) }] : []
    })
    // The best fit first. What surrounds another match, such as a tab list around its tabs, only repeats its text.
    const found = scored.sort((a, b) => a.extra - b.extra).map(s => s.element)
    if (!near) return found[0] ?? null
    return closest(found.filter(element => !found.some(other => other !== element && element.contains(other))), clean(near))
  }

  const CONTROLS = 'button,a,input,select,textarea,summary,label,[role],[tabindex],[aria-label]'
  const FIELDS = 'input:not([type=hidden]),textarea,select,[contenteditable=true]'
  const all = selector => [...document.body.querySelectorAll(selector)].filter(visible)
  const findControl = ({ target, near }) => pick(all(CONTROLS), target, near) ?? pick(all('*'), target, near)
  const findField = ({ target, near }) => {
    const fields = all(FIELDS)
    // "Note (optional)" is the note. "Search notes" is another field, although its name is shorter.
    const extraOf = (name, wanted) => name.length - wanted.length + (name.startsWith(wanted) ? 0 : 1000)
    // Many apps put a caption next to the field without connecting the two.
    return pick(fields, target, near, extraOf) ?? closest(fields, clean(target))
  }
  const until = async (check, limit = FIND_MS) => {
    for (const end = Date.now() + limit; ; await sleep(50)) {
      const found = check()
      if (found || Date.now() > end) return found
    }
  }

  // Acting

  const click = element => {
    if (element.closest(':disabled')) return // As for a visitor, nothing happens. What should have changed is checked next.
    element.scrollIntoView?.({ block: 'center' })
    const box = element.getBoundingClientRect()
    const at = { clientX: box.x + box.width / 2, clientY: box.y + box.height / 2, button: 0, detail: 1 }
    const pointer = { ...at, pointerId: 1, pointerType: 'mouse', isPrimary: true }
    const Pointer = window.PointerEvent ?? MouseEvent
    send(element, Pointer, 'pointerdown', { ...pointer, buttons: 1 })
    if (send(element, MouseEvent, 'mousedown', { ...at, buttons: 1 }))
      focus(element.closest('button,a[href],input,select,textarea,summary,[tabindex],[contenteditable=true]'))
    send(element, Pointer, 'pointerup', pointer)
    send(element, MouseEvent, 'mouseup', at)
    if (element.isConnected) send(element, MouseEvent, 'click', at)
  }

  const fill = (element, value) => {
    if (element.closest(':disabled') || element.readOnly) fail('输入框不能填写')
    if (/^(checkbox|radio)$/.test(element.type)) return click(element)
    focus(element)
    if (element.tagName === 'SELECT') {
      const wanted = clean(value)
      const options = [...element.options]
      const option = options.find(o => clean(o.text) === wanted || clean(o.value) === wanted) ?? options.find(o => clean(o.text).includes(wanted))
      if (!option) fail(`没有选项“${value}”`)
      value = option.value
    }
    if (isField(element)) {
      // React only notices a change that goes around the setter it puts on the element itself.
      const Type = { INPUT: HTMLInputElement, TEXTAREA: HTMLTextAreaElement, SELECT: HTMLSelectElement }[element.tagName]
      Object.getOwnPropertyDescriptor(Type.prototype, 'value').set.call(element, value)
    } else element.textContent = value
    send(element, InputEvent, 'input', { data: value, inputType: 'insertText' })
    send(element, Event, 'change')
  }

  const press = value => {
    const key = /^space$/i.test(value) ? ' ' : value
    const code = key === ' ' ? 'Space' : /^[a-z]$/i.test(key) ? `Key${key.toUpperCase()}` : /^\d$/.test(key) ? `Digit${key}` : key
    const codes = { ' ': 32, Enter: 13, Escape: 27, Tab: 9, Backspace: 8, Delete: 46, ArrowLeft: 37, ArrowUp: 38, ArrowRight: 39, ArrowDown: 40 }
    const keyCode = codes[key] ?? (key.length === 1 ? key.toUpperCase().charCodeAt(0) : 0)
    const element = active()
    const options = { key, code, keyCode, which: keyCode }
    const goOn = send(element, KeyboardEvent, 'keydown', options)
    // Browsers do these themselves, but only for real key presses.
    if (goOn && element.isConnected) {
      const button = element.matches('button,summary,a[href]')
      if (button && key === 'Enter') element.click()
      else if (element.tagName === 'INPUT' && key === 'Enter') element.form?.requestSubmit()
    }
    const released = send(element, KeyboardEvent, 'keyup', options)
    if (goOn && released && key === ' ' && element.isConnected && element.matches('button,summary,input[type=checkbox]')) element.click()
  }

  const perform = async step => {
    const { action, target = '', value = '' } = step
    const wanted = clean(target)
    if (action === 'click') click((await until(() => findControl(step))) ?? fail('找不到这个元素'))
    else if (action === 'fill') fill((await until(() => findField(step))) ?? fail('找不到这个输入框'), value)
    else if (action === 'press') press(value)
    else if (action === 'wait') await sleep(Math.min(Number(value) || 0, MAX_WAIT))
    else if (action === 'see') {
      if (!(await until(() => contains(document.body, wanted) || labelled(wanted)))) fail('但没有看到')
    } else if (action === 'not_see') {
      // An example in a hint, such as "for example: lunch", does not mean that the lunch is still there.
      if (!(await until(() => !mentions(read(document.body, false), wanted)))) fail('但仍然看得到')
    }
  }

  const describe = ({ action, target, value, near }) => {
    const where = near ? `“${near}”旁的` : ''
    return {
      click: `点击${where}“${target}”`,
      fill: `在${where}“${target}”填写“${value}”`,
      press: `按键 ${value}`,
      see: `应当看到“${target}”`,
      not_see: `不应看到“${target}”`,
    }[action] ?? action
  }

  const run = async () => {
    const root = document.getElementById('root')
    if (!(await until(() => root.childElementCount || root.textContent.trim(), START_MS))) return '应用没有显示内容'
    await sleep(300) // The first effects may still be filling in content.
    for (const step of steps) {
      try {
        await perform(step)
      } catch (error) {
        const shown = joined(read(document.body)).slice(0, 600)
        return `${describe(step)}，${error.message}\n当时页面上的文字：${shown}` // The visitor only sees the first line.
      }
      await sleep(50)
    }
    return ''
  }
  const parent = window.parent
  window.addEventListener('DOMContentLoaded', async () => {
    const detail = await run()
    await sleep(100) // An error thrown by the last step should arrive first.
    const data = Object.fromEntries(Object.keys(localStorage).map(key => [key, localStorage.getItem(key)]))
    parent.postMessage({ source: 'atoms-app', type: 'tested', detail, data }, '*')
  })
})()
