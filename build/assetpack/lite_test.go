package main

import (
	"archive/zip"
	"bytes"
	"io"
	"os"
	"path/filepath"
	"testing"
)

// Check the actual release archive. Assets outside the selective edits
// must be byte-identical to the source tree.
func TestLiteArchiveKeepsRuntime(t *testing.T) {
	dir := filepath.Join("..", "..", "internal", "gui", "assets")
	out := filepath.Join(t.TempDir(), "assets.zip")
	if err := packProfile(dir, out, true); err != nil {
		t.Fatal(err)
	}
	zr, err := zip.OpenReader(out)
	if err != nil {
		t.Fatal(err)
	}
	defer zr.Close()
	got := map[string][]byte{}
	for _, f := range zr.File {
		r, err := f.Open()
		if err != nil {
			t.Fatal(err)
		}
		b, err := io.ReadAll(r)
		r.Close()
		if err != nil {
			t.Fatal(err)
		}
		name := f.Name[len("assets/"):]
		if liteOmit[name] {
			t.Errorf("decorative asset %s is still shipped", name)
		}
		got[name] = b
	}
	if err := filepath.WalkDir(dir, func(p string, d os.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			return nil
		}
		name, err := filepath.Rel(dir, p)
		if err != nil {
			return err
		}
		name = filepath.ToSlash(name)
		if liteOmit[name] {
			return nil
		}
		b, err := os.ReadFile(p)
		if err != nil {
			return err
		}
		packed, ok := got[name]
		if !ok {
			t.Errorf("runtime asset %s was omitted", name)
			return nil
		}
		switch name {
		case "plugins/redact/demo.js":
			if !bytes.Contains(packed, []byte("let xqd = null;")) || len(packed) > 128 {
				t.Error("masking details lost their inert state, or demonstration code was shipped")
			}
		case "plugins/redact/client.js":
			if bytes.Contains(packed, []byte("class=\"msk-demo\"")) || !bytes.Contains(packed, []byte("maskPageOpen()")) {
				t.Error("masking page changed beyond the demonstration")
			}
			if !bytes.Contains(packed, []byte("id=\"maskDemo\" hidden style=\"display:none\"")) {
				t.Error("masked-request details lost their inert demonstration anchor")
			}
		case "app.js":
			if !bytes.Contains(packed, []byte("function navMorph(change) { change(); }")) ||
				bytes.Contains(packed, []byte("document.startViewTransition(change)")) {
				t.Error("sidebar layout did not take the synchronous path")
			}
		case "app.css":
			if bytes.Contains(packed, []byte("animation: si-sweep")) ||
				!bytes.Contains(packed, []byte("animation: si-spin .9s linear infinite")) ||
				!bytes.Contains(packed, []byte("grid-template-columns: minmax(250px, 34%) 1fr;")) {
				t.Error("session indexing lost its spinner or still has its decorative sweep")
			}
		case "plugins/usage/page.js":
			if !bytes.Contains(packed, []byte(`el("canvas", "si-canvas")`)) ||
				!bytes.Contains(packed, []byte(`hero.append(words, field, bar);`)) ||
				!bytes.Contains(packed, []byte(`const reduced = true;`)) ||
				!bytes.Contains(packed, []byte(`hero.setAttribute("role", "status");`)) ||
				!bytes.Contains(packed, []byte(`num.textContent = "100";`)) {
				t.Error("session indexing lost its reduced-motion illustration or readable progress")
			}
			const drawing = "  // the drawing:"
			originalStart, packedStart := bytes.Index(b, []byte(drawing)), bytes.Index(packed, []byte(drawing))
			if originalStart < 0 || packedStart < 0 || !bytes.Equal(b[originalStart:], packed[packedStart:]) {
				t.Error("upstream session drawing and the rest of the usage page must be kept intact")
			}
		default:
			if !bytes.Equal(b, packed) {
				t.Errorf("runtime asset %s changed", name)
			}
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestLitePackRejectsChangedUpstreamMarkup(t *testing.T) {
	for _, name := range []string{"index.html", "plugins/redact/client.js", "plugins/redact/demo.js", "app.js", "app.css", "plugins/usage/page.js"} {
		if _, err := liteAsset(name, []byte("different upstream markup")); err == nil {
			t.Errorf("%s changed without review", name)
		}
	}
}

func TestLitePackKeepsChangedSessionIllustration(t *testing.T) {
	const name = "plugins/usage/page.js"
	dir := filepath.Join("..", "..", "internal", "gui", "assets")
	b, err := os.ReadFile(filepath.Join(dir, filepath.FromSlash(name)))
	if err != nil {
		t.Fatal(err)
	}
	changed := bytes.Replace(b, []byte("const GAP = 14;"), []byte("const GAP = 15;"), 1)
	if bytes.Equal(b, changed) {
		t.Fatal("session drawing source no longer matches the fixture")
	}
	packed, err := liteAsset(name, changed)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Contains(packed, []byte("const GAP = 15;")) {
		t.Fatal("an upstream illustration change must be kept when its reduced-motion path is unchanged")
	}
	changed = bytes.Replace(b, []byte("const reduced = calm();"), []byte("const reduced = newMotionPreference();"), 1)
	if _, err := liteAsset(name, changed); err == nil {
		t.Fatal("a changed upstream motion path must be reviewed before packing")
	}
}
