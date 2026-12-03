// Web Streams supplied by a plugin must keep their original iterator path.
export const CustomProvider = async () => ({
  auth: {
    provider: "fixture-custom",
    methods: [{ type: "api", label: "Fixture key" }],
    loader: async () => ({
      fetch(url) {
        const payload = new TextEncoder().encode("custom plugin body");
        const stream = new ReadableStream({
          start(controller) {
            controller.enqueue(payload);
            controller.close();
          },
        });
        const response = new Response(stream, { status: 418, headers: { "x-fixture": "custom" } });
        if (new URL(url).pathname === "/locked") response.body.getReader();
        return response;
      },
    }),
  },
});
