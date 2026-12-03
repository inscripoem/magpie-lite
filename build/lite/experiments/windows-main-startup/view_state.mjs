// Read an isolated WebView2 page in the native lifecycle fixture.
const [port, operation = 'read'] = process.argv.slice(2);
const mode = operation === 'draft' ? 'main' : null;
const controller = new AbortController();
setTimeout(() => controller.abort(), 3500).unref();
const response = await fetch(`http://127.0.0.1:${port}/json/list`, { signal: controller.signal });
if (!response.ok) throw new Error(`WebView2 list returned ${response.status}`);

function read(target, script) {
  return new Promise((resolve, reject) => {
    const socket = new WebSocket(target.webSocketDebuggerUrl);
    const timer = setTimeout(() => {
      socket.close();
      reject(new Error('WebView2 evaluation timed out'));
    }, 2500);
    const done = (error, value) => {
      clearTimeout(timer);
      socket.close();
      if (error) reject(error);
      else resolve(value);
    };
    socket.addEventListener('open', () => socket.send(JSON.stringify({
      id: 1, method: 'Runtime.evaluate', params: { expression: script, returnByValue: true },
    })));
    socket.addEventListener('error', () => done(new Error('WebView2 debugger socket failed')), { once: true });
    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      if (message.id !== 1) return;
      const error = message.error?.message || message.result?.exceptionDetails?.text;
      done(error ? new Error(error) : null, message.result?.result?.value);
    });
  });
}

const state = `({
  ready: /^(interactive|complete)$/.test(document.readyState),
  visible: document.visibilityState === 'visible',
  providers: Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === 'Custom provider' && b.getClientRects().length),
  panel: Boolean(document.querySelector('#ptabs:not([hidden]) [data-ptab="agents"]')?.getClientRects().length) &&
    Boolean(document.querySelector('#view-agents:not(.loading) #agents')?.children.length),
  draft: document.querySelector('.editor input[placeholder="e.g. My Relay"]')?.value ?? '',
})`;
const editDraft = `(() => {
  const custom = Array.from(document.querySelectorAll('button')).find(b => b.textContent.trim() === 'Custom provider' && b.getClientRects().length);
  if (!custom) throw Error('Providers control missing');
  custom.click();
  const input = document.querySelector('.editor input[placeholder="e.g. My Relay"]');
  if (!input) throw Error('provider editor missing');
  input.value = 'Windows Lite unsaved test draft';
  input.dispatchEvent(new Event('input', { bubbles: true }));
  return input.value;
})()`;

const result = [];
for (const target of await response.json()) {
  if (target.type !== 'page') continue;
  const url = new URL(target.url);
  if (url.hostname !== 'wails.localhost') continue;
  const name = url.searchParams.get('mode') === 'panel' ? 'panel' : 'main';
  if (mode && name !== mode) continue;
  const value = await read(target, operation === 'draft' ? editDraft : state);
  result.push({ name, id: target.id, url: target.url, value });
}
process.stdout.write(JSON.stringify(result));
