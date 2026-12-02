package plugin

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"runtime"
	"testing"
)

// A slow reader must keep the decoded reply, not both its wire encoding
// and the payload. This changes no host protocol, credit or concurrency.
func TestReplyQueueRetainsOnePayload(t *testing.T) {
	h := &host{}
	c := &call{h: h, state: callActive, window: streamWindow, wake: make(chan struct{}, 1)}
	want := bytes.Repeat([]byte("streamed plugin reply\x00\xff"), 2000)
	wire, err := json.Marshal(message{Event: "chunk", Data: base64.StdEncoding.EncodeToString(want)})
	if err != nil {
		t.Fatal(err)
	}
	var incoming message
	if err := json.Unmarshal(wire, &incoming); err != nil {
		t.Fatal(err)
	}
	if !c.push(incoming) {
		t.Fatal("a valid plugin frame was refused")
	}
	if c.queued != len(want) || c.owed != len(want)+frameOverhead {
		t.Fatalf("credit changed: queued %d, owed %d", c.queued, c.owed)
	}
	got, ok := c.pop()
	if !ok || !bytes.Equal(got.raw, want) {
		t.Fatal("the client's decoded reply changed")
	}
	if len(got.Data) != 0 {
		t.Fatalf("one queued %d-byte reply retained %d redundant base64 bytes", len(want), len(got.Data))
	}
}

// Measure live Go heap with the production per-call window held behind
// slow readers. Each frame is parsed from a separate JSON wire message,
// as host.read does; sharing one constant would hide the retained copies.
// This is a component benchmark, not the whole program's RSS.
func BenchmarkReplyBacklog(b *testing.B) {
	for _, concurrent := range []int{5, 30} {
		b.Run(fmt.Sprintf("%d_calls", concurrent), func(b *testing.B) {
			var retained uint64
			for n := 0; n < b.N; n++ {
				runtime.GC()
				var before, after runtime.MemStats
				runtime.ReadMemStats(&before)
				calls := replyBacklog(b, concurrent)
				runtime.GC()
				runtime.ReadMemStats(&after)
				if after.HeapAlloc > before.HeapAlloc {
					retained += after.HeapAlloc - before.HeapAlloc
				}
				runtime.KeepAlive(calls)
			}
			b.ReportMetric(float64(retained)/float64(b.N), "retained-B")
		})
	}
}

func replyBacklog(b *testing.B, concurrent int) []*call {
	b.Helper()
	wire, err := json.Marshal(message{Event: "chunk", Data: base64.StdEncoding.EncodeToString(bytes.Repeat([]byte("x"), maxFrame))})
	if err != nil {
		b.Fatal(err)
	}
	calls := make([]*call, concurrent)
	for i := range calls {
		c := &call{h: &host{}, state: callActive, window: streamWindow, wake: make(chan struct{}, 1)}
		calls[i] = c
		for room := streamWindow; room >= maxFrame+frameOverhead; room -= maxFrame + frameOverhead {
			var m message
			if err := json.Unmarshal(wire, &m); err != nil {
				b.Fatal(err)
			}
			if !c.push(m) {
				b.Fatal("a compliant frame was refused")
			}
		}
	}
	return calls
}
