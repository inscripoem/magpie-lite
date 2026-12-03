// Same provider/API key as the second Magpie Lite benchmark fixture, but
// it delegates fetch to the host rather than providing its own hook.
const id = "lite-fixture-alt";
export const AlternateProvider = async () => ({
  config: async (cfg) => {
    cfg.provider ??= {};
    cfg.provider[id] = {
      name: "Lite benchmark fixture",
      npm: "@ai-sdk/openai-compatible",
      api: process.env.FAKE_BASE,
      models: { "lite-fixture-alt-1": { name: "Alternate fixture model" } },
    };
  },
  auth: {
    provider: id,
    methods: [{ type: "api", label: "Fixture key" }],
    loader: async (getAuth) => ({
      baseURL: process.env.FAKE_BASE,
      apiKey: (await getAuth()).key,
    }),
  },
});
