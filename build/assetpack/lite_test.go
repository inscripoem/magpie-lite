package main

import (
	"archive/zip"
	"bytes"
	"io"
	"os"
	"path/filepath"
	"testing"
)

// Test the actual release archive, not a second list of files. Every
// runtime asset except the two edited entry points must be byte-identical.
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
		if name == "plugins/redact/demo.js" {
			if !bytes.Contains(packed, []byte("let xqd = null;")) || len(packed) > 128 {
				t.Error("masking details lost their inert state, or demonstration code was shipped")
			}
		} else if name == "plugins/redact/client.js" {
			if bytes.Contains(packed, []byte("class=\"msk-demo\"")) || !bytes.Contains(packed, []byte("maskPageOpen()")) {
				t.Error("masking page changed beyond the demonstration")
			}
			if !bytes.Contains(packed, []byte("id=\"maskDemo\" hidden style=\"display:none\"")) {
				t.Error("masked-request details lost their inert demonstration anchor")
			}
		} else if !bytes.Equal(b, packed) {
			t.Errorf("runtime asset %s changed", name)
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}

func TestLitePackRejectsChangedUpstreamMarkup(t *testing.T) {
	for _, name := range []string{"index.html", "plugins/redact/client.js", "plugins/redact/demo.js"} {
		if _, err := liteAsset(name, []byte("different upstream markup")); err == nil {
			t.Errorf("%s changed without review", name)
		}
	}
}
