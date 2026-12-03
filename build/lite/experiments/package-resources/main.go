//go:build linux

// package-resources compares standard ZIP compression without changing an asset.
package main

import (
	"archive/zip"
	"bytes"
	"compress/flate"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"time"
)

type entry struct {
	Name   string `json:"name"`
	Method uint16 `json:"input_method"`
	Size   int    `json:"bytes"`
	SHA256 string `json:"sha256"`
	data   []byte
}

type profile struct {
	name  string
	level int
	png   bool
}

type sample struct {
	WallMS    float64 `json:"wall_ms"`
	CPUMS     float64 `json:"cpu_ms"`
	Allocated uint64  `json:"allocated_bytes"`
	Mallocs   uint64  `json:"mallocs"`
}

type result struct {
	Name     string   `json:"name"`
	Bytes    int      `json:"bytes"`
	SHA256   string   `json:"sha256"`
	Savings  int      `json:"savings_bytes"`
	Changed  []string `json:"changed_methods"`
	Encode   []sample `json:"encode"`
	Decode   []sample `json:"decode"`
	Verified bool     `json:"every_entry_verified"`
	Repeated bool     `json:"repeated_output_verified"`
	archive  []byte
}

var bestWriters = sync.Pool{}

type pooledWriter struct{ *flate.Writer }

func (w pooledWriter) Close() error {
	err := w.Writer.Close()
	if err == nil {
		bestWriters.Put(w.Writer)
	}
	return err
}

func check(err error) {
	if err != nil {
		panic(err)
	}
}

func hash(b []byte) string {
	sum := sha256.Sum256(b)
	return hex.EncodeToString(sum[:])
}

func readEntries(data []byte) []entry {
	z, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	check(err)
	seen := map[string]bool{}
	var entries []entry
	for _, file := range z.File {
		if seen[file.Name] || file.FileInfo().IsDir() || (file.Method != zip.Store && file.Method != zip.Deflate) {
			panic("input contains duplicate, directory, or unsupported entry: " + file.Name)
		}
		seen[file.Name] = true
		f, err := file.Open()
		check(err)
		b, err := io.ReadAll(f)
		check(err)
		check(f.Close())
		entries = append(entries, entry{Name: file.Name, Method: file.Method, Size: len(b), SHA256: hash(b), data: b})
	}
	return entries
}

func encode(entries []entry, p profile) []byte {
	var out bytes.Buffer
	z := zip.NewWriter(&out)
	if p.level != flate.DefaultCompression {
		z.RegisterCompressor(zip.Deflate, func(w io.Writer) (io.WriteCloser, error) {
			if kept := bestWriters.Get(); kept != nil {
				fw := kept.(*flate.Writer)
				fw.Reset(w)
				return pooledWriter{fw}, nil
			}
			fw, err := flate.NewWriter(w, p.level)
			return pooledWriter{fw}, err
		})
	}
	for _, e := range entries {
		method := e.Method
		if p.png && filepath.Ext(e.Name) == ".png" {
			method = zip.Deflate
		}
		w, err := z.CreateHeader(&zip.FileHeader{Name: e.Name, Method: method})
		check(err)
		_, err = w.Write(e.data)
		check(err)
	}
	check(z.Close())
	return out.Bytes()
}

func verify(data []byte, want []entry) []string {
	got := readEntries(data)
	if len(got) != len(want) {
		panic("entry count changed")
	}
	changed := []string{}
	for i, e := range got {
		if e.Name != want[i].Name || e.Size != want[i].Size || e.SHA256 != want[i].SHA256 || !bytes.Equal(e.data, want[i].data) {
			panic("entry content or order changed: " + e.Name)
		}
		if e.Method != want[i].Method {
			changed = append(changed, e.Name)
		}
	}
	return changed
}

func cpuMS() float64 {
	var usage syscall.Rusage
	check(syscall.Getrusage(syscall.RUSAGE_SELF, &usage))
	return float64(usage.Utime.Sec+usage.Stime.Sec)*1000 + float64(usage.Utime.Usec+usage.Stime.Usec)/1000
}

func measure(fn func()) sample {
	runtime.GC()
	var before, after runtime.MemStats
	runtime.ReadMemStats(&before)
	cpu := cpuMS()
	start := time.Now()
	fn()
	elapsed := time.Since(start)
	usedCPU := cpuMS() - cpu
	runtime.ReadMemStats(&after)
	return sample{WallMS: float64(elapsed.Nanoseconds()) / 1e6, CPUMS: usedCPU,
		Allocated: after.TotalAlloc - before.TotalAlloc, Mallocs: after.Mallocs - before.Mallocs}
}

// decode matches packedAssets' fixed-size allocation and archive/zip reader.
// It performs a cold application read of every asset, without a browser cache.
func decode(data []byte) {
	z, err := zip.NewReader(bytes.NewReader(data), int64(len(data)))
	check(err)
	for _, file := range z.File {
		f, err := file.Open()
		check(err)
		b := make([]byte, file.UncompressedSize64)
		_, err = io.ReadFull(f, b)
		check(err)
		check(f.Close())
		runtime.KeepAlive(b)
	}
}

func main() {
	input := flag.String("input", "", "existing assetpack ZIP")
	expected := flag.String("sha256", "", "required input SHA-256")
	out := flag.String("out", "", "new experiment output directory")
	trials := flag.Int("trials", 3, "alternating compression trials, zero verifies only")
	decodeTrials := flag.Int("decode-trials", 12, "alternating whole-archive decode trials, zero verifies only")
	flag.Parse()
	if *input == "" || *expected == "" || *out == "" || *trials < 0 || *decodeTrials < 0 {
		panic("input, sha256, out, and nonnegative trial counts are required")
	}
	if runtime.GOOS != "linux" {
		panic("this process CPU measurement requires Linux")
	}
	check(os.MkdirAll(*out, 0700))
	source, err := os.ReadFile(*input)
	check(err)
	if hash(source) != *expected {
		panic("input ZIP SHA-256 differs")
	}
	entries := readEntries(source)
	profiles := []profile{{"default", flate.DefaultCompression, false}, {"best", flate.BestCompression, false}, {"best-png", flate.BestCompression, true}}
	var results []result
	for _, p := range profiles {
		data := encode(entries, p)
		if p.name == "default" && !bytes.Equal(data, source) {
			panic("default recompression is not byte-identical to input assetpack ZIP")
		}
		changed := verify(data, entries)
		check(os.WriteFile(filepath.Join(*out, p.name+".zip"), data, 0600))
		results = append(results, result{Name: p.name, Bytes: len(data), SHA256: hash(data),
			Savings: len(source) - len(data), Changed: changed, Verified: true, archive: data})
	}
	for trial := 0; trial < *trials; trial++ {
		for n := range profiles {
			i := n
			if trial%2 == 1 {
				i = len(profiles) - 1 - n
			}
			var data []byte
			s := measure(func() { data = encode(entries, profiles[i]) })
			if !bytes.Equal(data, results[i].archive) {
				panic("repeated compression was not deterministic")
			}
			results[i].Repeated = true
			results[i].Encode = append(results[i].Encode, s)
		}
	}
	for trial := 0; trial < *decodeTrials; trial++ {
		for n := range results {
			i := n
			if trial%2 == 1 {
				i = len(results) - 1 - n
			}
			s := measure(func() { decode(results[i].archive) })
			results[i].Decode = append(results[i].Decode, s)
		}
	}
	report := struct {
		GoVersion string   `json:"go_version"`
		Platform  string   `json:"platform"`
		Input     string   `json:"input_sha256"`
		Entries   []entry  `json:"entries"`
		Profiles  []result `json:"profiles"`
	}{runtime.Version(), runtime.GOOS + "/" + runtime.GOARCH, hash(source), entries, results}
	b, err := json.MarshalIndent(report, "", "  ")
	check(err)
	check(os.WriteFile(filepath.Join(*out, "report.json"), append(b, '\n'), 0600))
	fmt.Printf("verified %d entries in %d profiles; compression trials %d, decode trials %d\n", len(entries), len(results), *trials, *decodeTrials)
}
