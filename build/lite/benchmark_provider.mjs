// A second provider plugin for local performance comparisons. It uses the
// host's normal API-key loader and fetch call against the synthetic vendor.
const id = "lite-fixture-alt"

export const AlternateProvider = async () => ({
  config: async (cfg) => {
    cfg.provider ??= {}
    cfg.provider[id] = {
      name: "Lite benchmark fixture",
      npm: "@ai-sdk/openai-compatible",
      api: process.env.FAKE_BASE,
      models: { "lite-fixture-alt-1": { name: "Alternate fixture model" } },
    }
  },
  auth: {
    provider: id,
    methods: [{ type: "api", label: "Fixture key" }],
    loader: async (getAuth) => ({
      baseURL: process.env.FAKE_BASE,
      async fetch(url, init) {
        const { key } = await getAuth()
        const headers = new Headers(init.headers)
        headers.set("authorization", `Bearer ${key}`)
        return fetch(url, { ...init, headers })
      },
    }),
  },
})
