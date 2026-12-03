package sidecar

import (
	"os"
	"path/filepath"
	"syscall"
	"testing"
	"time"
)

func TestFIFOIsNotOpenedOrReplaced(t *testing.T) {
	pipe := filepath.Join(t.TempDir(), "index")
	if err := syscall.Mkfifo(pipe, 0o600); err != nil {
		t.Fatal(err)
	}
	done := make(chan bool, 1)
	go func() {
		wrote, err := Publish(pipe, []byte(`{"provider":{}}`))
		done <- !wrote && err != nil && !isCurrent(pipe, "unused", 2)
	}()
	select {
	case rejected := <-done:
		if !rejected {
			t.Fatal("nonregular derived file was used or replaced")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("optional writer blocked on a FIFO")
	}
	if st, err := os.Lstat(pipe); err != nil || st.Mode()&os.ModeNamedPipe == 0 {
		t.Fatalf("FIFO was changed: %v", err)
	}
}
