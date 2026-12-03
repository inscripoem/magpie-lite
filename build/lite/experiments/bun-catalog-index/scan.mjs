export function spans(bytes) {
  let i = 0
  const fail = () => { throw new SyntaxError("invalid JSON at " + i) }
  const blank = () => {
    while (bytes[i] === 32 || bytes[i] === 9 || bytes[i] === 10 || bytes[i] === 13) i++
  }
  const digit = (n) => n >= 48 && n <= 57
  const hex = (n) => digit(n) || (n >= 65 && n <= 70) || (n >= 97 && n <= 102)
  const string = () => {
    if (bytes[i++] !== 34) fail()
    while (i < bytes.length) {
      const c = bytes[i++]
      if (c === 34) return
      if (c < 32) fail()
      if (c !== 92) continue
      const escape = bytes[i++]
      if (escape === 117) {
        for (let j = 0; j < 4; j++) if (!hex(bytes[i++])) fail()
      } else if (escape !== 34 && escape !== 92 && escape !== 47 && escape !== 98 &&
                 escape !== 102 && escape !== 110 && escape !== 114 && escape !== 116) fail()
    }
    fail()
  }
  const digits = () => {
    if (!digit(bytes[i])) fail()
    while (digit(bytes[i])) i++
  }
  const number = () => {
    if (bytes[i] === 45) i++
    if (bytes[i] === 48) i++
    else digits()
    if (bytes[i] === 46) { i++; digits() }
    if (bytes[i] === 69 || bytes[i] === 101) {
      i++
      if (bytes[i] === 43 || bytes[i] === 45) i++
      digits()
    }
  }
  const word = (literal) => {
    for (let at = 0; at < literal.length; at++) if (bytes[i++] !== literal.charCodeAt(at)) fail()
  }
  function value() {
    blank()
    switch (bytes[i]) {
      case 34: string(); return
      case 123: object(); return
      case 91:
        i++
        blank()
        if (bytes[i] !== 93) {
          value()
          blank()
          while (bytes[i] === 44) { i++; value(); blank() }
        }
        if (bytes[i++] !== 93) fail()
        return
      case 116: word("true"); return
      case 102: word("false"); return
      case 110: word("null"); return
      default: number()
    }
  }
  function object(top) {
    if (bytes[i++] !== 123) fail()
    blank()
    if (bytes[i] !== 125) {
      for (;;) {
        const key = i
        string()
        const keyEnd = i
        blank()
        if (bytes[i++] !== 58) fail()
        blank()
        const start = i
        value()
        if (top) top.set(JSON.parse(bytes.toString("utf8", key, keyEnd)), [start, i])
        blank()
        if (bytes[i] !== 44) break
        i++
        blank()
      }
    }
    if (bytes[i++] !== 125) fail()
  }
  const indexed = new Map()
  blank()
  object(indexed)
  blank()
  if (i !== bytes.length) fail()
  return indexed
}
