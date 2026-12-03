((sources) => {
  const tables = {};
  for (const [lang, original] of Object.entries(sources)) {
    let json = original;
    const publish = (value) => {
      Object.defineProperty(tables, lang, { value, writable: true, enumerable: true, configurable: true });
      json = null;
      return value;
    };
    Object.defineProperty(tables, lang, {
      enumerable: true,
      configurable: true,
      get() { return publish(JSON.parse(json)); },
      set(value) { publish(value); },
    });
  }
  return tables;
})
