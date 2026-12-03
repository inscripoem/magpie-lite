package main

import (
	"bytes"
	"crypto/sha256"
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
			before: "grid-template-columns: minmax(250px, 34%) 1fr; align-items: center; gap: 8px; min-height: 164px; padding: 0 0 0 26px;",
			after:  "grid-template-columns: minmax(0, 1fr); align-items: center; min-height: 164px; padding: 0 26px;",
		},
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
			before: `// sessIndexHero is the show put on while the session files are read: the
// words and how far it has got on the left, on the right a field of dots, the
// heatmap's cells, that light up as the files land, a wave running through
// them; a hairline along the foot. Still with reduced motion.
`,
			after: "// The session index reports its progress in text and a bar.\n",
		},
		{
			before: `  const field = el("div", "si-field");
  const cv = el("canvas", "si-canvas");
  cv.setAttribute("aria-hidden", "true");
  field.append(cv);
`,
		},
		{
			before: `  hero.append(words, field, bar);

  const reduced = calm();
  let frac = 0, shown = 0, known = false, tipAt = Date.now(), tipI = 0, rate = 0, last = null;
`,
			after: `  hero.append(words, bar);

  let frac = 0, known = false, tipAt = Date.now(), tipI = 0, rate = 0, last = null;
`,
		},
		{
			before: "        frac = 1;\n        fill.style.width = \"100%\";\n",
			after:  "        frac = 1;\n        num.textContent = \"100\";\n        fill.style.width = \"100%\";\n",
		},
		{
			before: "    frac = Math.max(frac, f);\n    hero.classList.toggle(\"known\", known);\n",
			after: `    frac = Math.max(frac, f);
    const percent = known ? String(Math.floor(frac * 100)) : "";
    if (num.textContent !== percent) num.textContent = percent;
    hero.classList.toggle("known", known);
`,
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
	if name == "plugins/usage/page.js" {
		return omitSessionCanvas(name, b)
	}
	return b, nil
}

func omitSessionCanvas(name string, b []byte) ([]byte, error) {
	startTag := []byte("    if (reduced) paint(0);\n  };\n\n  // the drawing:")
	endTag := []byte("const sessKey = (s) => s.agent")
	if bytes.Count(b, startTag) == 1 && bytes.Count(b, endTag) == 1 {
		start, end := bytes.Index(b, startTag), bytes.Index(b, endTag)
		if start < end {
			// Pin only the removed drawing code, so unrelated usage page
			// changes do not need to update the packing profile.
			digest := fmt.Sprintf("%x", sha256.Sum256(b[start:end]))
			if digest == "b46316e96a76060907f95db82df437bad9238a14b77aeabdbf9ff763d50e6de4" {
				out := append(bytes.Clone(b[:start]), "  };\n  return hero;\n}\n"...)
				return append(out, b[end:]...), nil
			}
		}
	}
	return nil, fmt.Errorf("lite assets: %s session illustration changed upstream; review before packing", name)
}
