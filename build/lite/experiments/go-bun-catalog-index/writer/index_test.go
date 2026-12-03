package sidecar

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"sync"
	"testing"
)

func TestOriginalSpans(t *testing.T) {
	raw := []byte(`{ "a":[1,{"z":"\"}, ["}], "__proto__":{"data":1}, "\u0061":-1e100,
		"\ud800":null, "\ufffd":true, "unicode 欧":"模型" }` + "\n")
	got, err := members(raw)
	if err != nil {
		t.Fatal(err)
	}
	want := [][2]string{
		{`"a"`, `[1,{"z":"\"}, ["}]`},
		{`"__proto__"`, `{"data":1}`},
		{`"\u0061"`, "-1e100"},
		{`"\ud800"`, "null"},
		{`"\ufffd"`, "true"},
		{`"unicode 欧"`, `"模型"`},
	}
	actual := make([][2]string, 0, len(got))
	for _, entry := range got {
		actual = append(actual, [2]string{string(entry.Key), string(raw[entry.Start:entry.End])})
	}
	if !reflect.DeepEqual(actual, want) {
		t.Fatalf("spans = %q, want %q", actual, want)
	}
	for _, invalid := range []string{`{"x":1,}`, `{"x":01}`, `{"x":"\q"}`, `{"x":[1,]}`,
		`{"x":},"x":2}`, `{"x":1} {}`, `[{"x":1}]`, `true`, `null`} {
		if _, err := members([]byte(invalid)); err == nil {
			t.Errorf("indexed invalid or unsuitable source %q", invalid)
		}
	}
}

func readSnapshot(t *testing.T, file *os.File) (Manifest, []byte) {
	t.Helper()
	m, err := ReadManifest(file)
	if err != nil {
		t.Fatal(err)
	}
	b, err := io.ReadAll(file)
	if err != nil {
		t.Fatal(err)
	}
	sum := sha256.Sum256(b)
	if len(b) != m.Size || hex.EncodeToString(sum[:]) != m.SHA256 {
		t.Fatalf("manifest does not bind its own snapshot: %s", b)
	}
	return m, b
}

func TestPublicationAndOldFD(t *testing.T) {
	dir := t.TempDir()
	live, idx := filepath.Join(dir, "models.json"), filepath.Join(dir, "models.bun-v1")
	a, b := []byte(`{"one":{"api":"old"}}`), []byte(`{"one":{"api":"new"}}`)
	if err := os.WriteFile(live, a, 0o600); err != nil {
		t.Fatal(err)
	}
	if changed, err := Publish(idx, a); err != nil || !changed {
		t.Fatalf("first publish = %v, %v", changed, err)
	}
	old, err := os.Open(idx)
	if err != nil {
		t.Fatal(err)
	}
	defer old.Close()
	before, _ := old.Stat()
	if changed, err := Publish(idx, a); err != nil || changed {
		t.Fatalf("repeat = %v, %v", changed, err)
	}
	after, _ := os.Stat(idx)
	if !os.SameFile(before, after) {
		t.Fatal("identical raw changed the artifact inode")
	}
	if _, err := Publish(idx, []byte(`{"broken":`)); err == nil {
		t.Fatal("invalid update must not publish")
	}
	if changed, err := Publish(idx, b); err != nil || !changed {
		t.Fatalf("replacement = %v, %v", changed, err)
	}
	_, got := readSnapshot(t, old)
	if !bytes.Equal(got, a) {
		t.Fatalf("old descriptor was overwritten: %s", got)
	}
	curr, err := os.Open(idx)
	if err != nil {
		t.Fatal(err)
	}
	defer curr.Close()
	manifest, got := readSnapshot(t, curr)
	if !bytes.Equal(got, b) || len(manifest.Members) != 1 {
		t.Fatalf("new snapshot invalid: %s", got)
	}
	original, err := os.ReadFile(live)
	if err != nil || !bytes.Equal(original, a) {
		t.Fatalf("derived writer changed the canonical raw file: %s, %v", original, err)
	}
}

func TestCorruptSidecarRepair(t *testing.T) {
	idx := filepath.Join(t.TempDir(), "sidecar")
	raw := []byte(`{"provider":{"models":{}}}`)
	if _, err := Publish(idx, raw); err != nil {
		t.Fatal(err)
	}
	initial, err := os.ReadFile(idx)
	if err != nil {
		t.Fatal(err)
	}
	initial[len(initial)-1] = '!'
	if err := os.WriteFile(idx, initial, 0o600); err != nil {
		t.Fatal(err)
	}
	if changed, err := Publish(idx, raw); err != nil || !changed {
		t.Fatalf("repair = %v, %v", changed, err)
	}
}

func TestConcurrentIndependentPublishers(t *testing.T) {
	idx := filepath.Join(t.TempDir(), "index")
	a, b := []byte(`{"a":[1,2]}`), []byte(`{"b":{"capabilities":[]}}`)
	if _, err := Publish(idx, a); err != nil {
		t.Fatal(err)
	}
	var wg sync.WaitGroup
	errs := make(chan error, 2)
	for _, raw := range [][]byte{a, b} {
		wg.Add(1)
		go func(raw []byte) {
			defer wg.Done()
			for i := 0; i < 10; i++ {
				if _, err := Publish(idx, raw); err != nil {
					errs <- err
					return
				}
			}
		}(raw)
	}
	for i := 0; i < 20; i++ {
		f, err := os.Open(idx)
		if err != nil {
			t.Fatal(err)
		}
		_, data := readSnapshot(t, f)
		f.Close()
		if !bytes.Equal(data, a) && !bytes.Equal(data, b) {
			t.Fatalf("mixed snapshot %s", data)
		}
	}
	wg.Wait()
	close(errs)
	for err := range errs {
		t.Error(err)
	}
}

func TestFixtureBudget(t *testing.T) {
	fixture := os.Getenv("LITE_CATALOG_FIXTURE")
	if fixture == "" {
		t.Skip("no local packaged fixture requested")
	}
	raw, err := os.ReadFile(fixture)
	if err != nil {
		t.Fatal(err)
	}
	idx := filepath.Join(t.TempDir(), "sidecar")
	if changed, err := Publish(idx, raw); err != nil || !changed {
		t.Fatalf("fixture publication = %v, %v", changed, err)
	}
	f, err := os.Open(idx)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	manifest, err := ReadManifest(f)
	if err != nil {
		t.Fatal(err)
	}
	indexBytes, err := f.Seek(0, io.SeekCurrent)
	if err != nil {
		t.Fatal(err)
	}
	t.Logf("exact catalog %d bytes, providers %d, index/header overhead %d bytes, immutable snapshot %d bytes",
		len(raw), len(manifest.Members), indexBytes, indexBytes+int64(len(raw)))
}
