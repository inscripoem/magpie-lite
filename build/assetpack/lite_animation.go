package main

import (
	"bytes"
	"fmt"
)

type liteEdit struct {
	before string
	after  string
}

// Apply the existing no-snapshot path for side/top navigation. Keep the
// real layout update and all other controls and transitions in app.js.
var liteAnimationEdits = map[string][]liteEdit{
	"app.js": {
		{
			before: `// the layouts trade places as one motion (.nav-morph); at once without view
// transitions, for less motion, and on Linux (WebKitGTK crashes in one);
// a transition past MORPH_MAX is cut short
var MORPH_MAX = 1500;
function navMorph(change) {
  if (navCalm() || !document.startViewTransition || document.body.classList.contains("linux")) { change(); return; }
  const root = document.documentElement;
  root.classList.add("nav-morph");
  const vt = document.startViewTransition(change);
  const stuck = setTimeout(() => vt.skipTransition(), MORPH_MAX);
  vt.finished.finally(() => { clearTimeout(stuck); root.classList.remove("nav-morph"); });
}
`,
			after: "function navMorph(change) { change(); }\n",
		},
	},
	"app.css": {
		{
			before: `.si-bar i { position: absolute; inset: 0 auto 0 0; width: 22%; background: linear-gradient(90deg, transparent, var(--accent));
  box-shadow: 0 0 8px color-mix(in srgb, var(--accent) 60%, transparent);
  animation: si-sweep 2.2s cubic-bezier(.5, 0, .3, 1) infinite; }
@keyframes si-sweep { from { transform: translateX(-100%); } to { transform: translateX(560%); } }
.sess-indexing.known .si-bar i { animation: none; transform: none; transition: width .5s ease-out; background: var(--accent); }
`,
			after: `.si-bar i { position: absolute; inset: 0 auto 0 0; width: 100%; background: var(--accent); opacity: .35; }
.sess-indexing.known .si-bar i { opacity: 1; transition: width .5s ease-out; }
`,
		},
	},
	"plugins/usage/page.js": {
		{
			// Keep the original illustration and layout. Its existing reduced
			// path paints only on progress updates, without a drawing loop.
			before: `  hero.append(words, field, bar);

  const reduced = calm();
`,
			after: `  hero.append(words, field, bar);

  const reduced = true;
`,
		},
		{
			before: "        frac = 1;\n        fill.style.width = \"100%\";\n",
			after:  "        frac = 1;\n        num.textContent = \"100\";\n        fill.style.width = \"100%\";\n",
		},
	},
}

func liteAnimationAsset(name string, b []byte) ([]byte, error) {
	for _, edit := range liteAnimationEdits[name] {
		from := []byte(edit.before)
		if bytes.Count(b, from) != 1 {
			return nil, fmt.Errorf("lite assets: %s animation markup changed upstream; review before packing", name)
		}
		b = bytes.Replace(b, from, []byte(edit.after), 1)
	}
	return b, nil
}
