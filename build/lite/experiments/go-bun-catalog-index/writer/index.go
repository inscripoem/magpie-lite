// Package sidecar writes a disposable index over the original provider JSON.
package sidecar

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
)

const (
	magic        = "MPCAT1\x00\x00"
	prefix       = len(magic) + 4 + sha256.Size
	maxCatalog   = 64 << 20
	maxManifest  = 256 << 10
	maxProviders = 4096
)

type Member struct {
	Key   json.RawMessage `json:"key"`
	Start int             `json:"start"`
	End   int             `json:"end"`
}

type Manifest struct {
	Size    int      `json:"size"`
	SHA256  string   `json:"sha256"`
	Members []Member `json:"members"`
}

var errUnsupported = errors.New("catalog cannot use the derived host index")

func whitespace(data []byte, i int) int {
	for i < len(data) {
		switch data[i] {
		case ' ', '\t', '\r', '\n':
			i++
		default:
			return i
		}
	}
	return i
}

// quotedEnd is used only after json.Valid has checked every escape and boundary.
func quotedEnd(data []byte, i int) int {
	for i++; ; i++ {
		switch data[i] {
		case '"':
			return i + 1
		case '\\':
			i++
		}
	}
}

func valueEnd(data []byte, i int) int {
	depth := 0
	for {
		switch data[i] {
		case '"':
			i = quotedEnd(data, i)
			continue
		case '{', '[':
			depth++
		case '}':
			if depth == 0 {
				return i
			}
			depth--
		case ']':
			depth--
		case ',':
			if depth == 0 {
				return i
			}
		}
		i++
	}
}

// members retains the original quoted key tokens, including duplicates. The
// host decodes the keys with JSON.parse, so it makes JavaScript's exact
// Unicode and duplicate-last decisions. Offsets address the unchanged bytes.
func members(data []byte) ([]Member, error) {
	if len(data) == 0 || len(data) > maxCatalog || !json.Valid(data) {
		return nil, errUnsupported
	}
	i := whitespace(data, 0)
	if data[i] != '{' {
		return nil, errUnsupported
	}
	i = whitespace(data, i+1)
	var entries []Member
	keyBytes := 0
	for data[i] != '}' {
		keyStart := i
		keyEnd := quotedEnd(data, i)
		keyBytes += keyEnd - keyStart
		if len(entries) == maxProviders || keyBytes > maxManifest/2 {
			return nil, errUnsupported
		}
		start := whitespace(data, whitespace(data, keyEnd)+1) // after the colon
		next := valueEnd(data, start)
		end := next
		for end > start && whitespace(data[:end], end-1) == end {
			end--
		}
		entries = append(entries, Member{json.RawMessage(data[keyStart:keyEnd]), start, end})
		i = next
		if data[i] == ',' {
			i = whitespace(data, i+1)
		}
	}
	return entries, nil
}

func ReadManifest(r io.Reader) (Manifest, error) {
	var header [prefix]byte
	if _, err := io.ReadFull(r, header[:]); err != nil {
		return Manifest{}, err
	}
	n := binary.BigEndian.Uint32(header[len(magic):])
	if string(header[:len(magic)]) != magic || n == 0 || n > maxManifest {
		return Manifest{}, errUnsupported
	}
	body := make([]byte, n)
	if _, err := io.ReadFull(r, body); err != nil {
		return Manifest{}, err
	}
	check := sha256.Sum256(body)
	if !bytes.Equal(check[:], header[len(magic)+4:]) {
		return Manifest{}, errUnsupported
	}
	var manifest Manifest
	if err := json.Unmarshal(body, &manifest); err != nil {
		return Manifest{}, err
	}
	if manifest.Size <= 0 || manifest.Size > maxCatalog || len(manifest.Members) > maxProviders {
		return Manifest{}, errUnsupported
	}
	return manifest, nil
}

// isCurrent avoids reparsing a source whose content has already been indexed.
// Readers still bind the snapshot to the current raw catalog by digest.
func isCurrent(path, sha string, size int) bool {
	f, err := os.OpenFile(path, indexReadFlags, 0)
	if err != nil {
		return false
	}
	defer f.Close()
	if st, err := f.Stat(); err != nil || !st.Mode().IsRegular() {
		return false
	}
	m, err := ReadManifest(f)
	if err != nil || m.Size != size || m.SHA256 != sha {
		return false
	}
	// Repair corrupt payloads opportunistically instead of leaving the host
	// on its correct legacy fallback indefinitely.
	h := sha256.New()
	n, err := io.Copy(h, io.LimitReader(f, int64(size)+1))
	return err == nil && n == int64(size) && hex.EncodeToString(h.Sum(nil)) == sha
}

// Publish writes a private atomic derived cache file. Call it only after the
// original writer successfully publishes raw. A failure here does not alter
// that file or make the original refresh fail.
func Publish(path string, raw []byte) (bool, error) {
	if len(raw) == 0 || len(raw) > maxCatalog {
		return false, errUnsupported
	}
	if st, err := os.Lstat(path); err == nil && !st.Mode().IsRegular() {
		return false, errUnsupported
	}
	sum := sha256.Sum256(raw)
	sha := hex.EncodeToString(sum[:])
	if isCurrent(path, sha, len(raw)) {
		return false, nil
	}
	index, err := members(raw)
	if err != nil {
		return false, err
	}
	encoded, err := json.Marshal(Manifest{len(raw), sha, index})
	if err != nil {
		return false, err
	}
	if len(encoded) > maxManifest {
		return false, errUnsupported
	}
	var header [prefix]byte
	copy(header[:], magic)
	binary.BigEndian.PutUint32(header[len(magic):], uint32(len(encoded)))
	check := sha256.Sum256(encoded)
	copy(header[len(magic)+4:], check[:])
	dir := filepath.Dir(path)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return false, err
	}
	f, err := os.CreateTemp(dir, ".catalog-host-*")
	if err != nil {
		return false, err
	}
	name := f.Name()
	defer os.Remove(name)
	defer f.Close()
	for _, part := range [][]byte{header[:], encoded, raw} {
		if _, err := f.Write(part); err != nil {
			return false, err
		}
	}
	if err := f.Close(); err != nil {
		return false, err
	}
	if err := os.Rename(name, path); err != nil {
		return false, fmt.Errorf("publish catalog index: %w", err)
	}
	return true, nil
}
