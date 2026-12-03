package gateway

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/yetone/magpie/internal/provider"
	"github.com/yetone/magpie/internal/settings"
	"github.com/yetone/magpie/internal/usage"
)

func TestRecentCallReleasesDeferredObserverMask(t *testing.T) {
	fresh(t)
	const word = "probe-confidential-word"
	const tail = "after-the-preview"
	const reply = `{"id":"c1","object":"chat.completion","model":"m1","choices":[{"index":0,"message":{"role":"assistant","content":"done"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":1}}`
	const secret = archiveKey
	body := `{"model":"unmasked/m1","messages":[{"role":"user","content":"` + word + " " + secret + " " + strings.Repeat("x ", callBodyLimit/2) + tail + `"}]}`
	forwarded := make(chan string, 1)
	vendor := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		data, err := io.ReadAll(r.Body)
		if err != nil {
			http.Error(w, "read failed", http.StatusBadRequest)
			return
		}
		select {
		case forwarded <- string(data):
		default:
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, reply)
	}))
	defer vendor.Close()
	if err := provider.Save(provider.Provider{ID: "unmasked", Name: "Unmasked", Key: "fixture-key", Models: []string{"m1"}, Chat: vendor.URL + "/v1", Unredacted: true}); err != nil {
		t.Fatal(err)
	}
	if err := settings.Save(settings.Settings{Redact: true, RedactModelOff: true, RedactWords: []string{word}, RequestArchive: true}); err != nil {
		t.Fatal(err)
	}
	bucket := &memBucket{objs: map[string][]byte{}}
	archiveTo(t, bucket)
	observer := &fakeObserver{watch: true, bodies: usage.WholeBodies}
	t.Cleanup(usage.Observe(observer))
	s := New()
	w := httptest.NewRecorder()
	r := httptest.NewRequest(http.MethodPost, "/v1/chat/completions", strings.NewReader(body))
	s.Handler().ServeHTTP(w, r)
	archivePending.Wait()
	if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), `"content":"done"`) {
		t.Fatalf("status %d with unexpected response", w.Code)
	}
	select {
	case got := <-forwarded:
		if !strings.Contains(got, word) || !strings.Contains(got, secret) || !strings.Contains(got, tail) {
			t.Fatal("unmasked route changed the vendor input")
		}
	default:
		t.Fatal("fixture vendor did not receive a request")
	}
	calls := s.Recent()
	if len(calls) != 1 {
		t.Fatalf("Recent calls kept %d rows, want 1", len(calls))
	}
	got := calls[0]
	if got.maskIn != nil || got.wholeIn != nil || got.wholeOut != nil {
		t.Error("Recent calls retained an observer-only body")
	}
	if n := len(got.RequestBody); n != callBodyLimit || !got.RequestTruncated || !strings.Contains(got.RequestBody, word) {
		t.Fatalf("Recent request preview length %d, cutoff %v, fixture word present %v", n, got.RequestTruncated, strings.Contains(got.RequestBody, word))
	}
	// Recent calls captures inside the response model naming writer. The
	// preview and the client can have different model names in the reply.
	if got.ResponseTruncated || !strings.Contains(got.ResponseBody, `"content":"done"`) {
		t.Fatal("Recent calls changed the response text or cutoff")
	}
	row, ok := s.RecentCall(got.ID)
	if !ok || row.RequestBody != got.RequestBody || row.ResponseBody != got.ResponseBody {
		t.Fatal("reading the Recent call by ID changed the preview")
	}
	observer.mu.Lock()
	defer observer.mu.Unlock()
	if len(observer.rows) != 1 || !strings.Contains(observer.rows[0].BodyIn, tail) || strings.Contains(observer.rows[0].BodyIn, word) || strings.Contains(observer.rows[0].BodyIn, secret) || !strings.Contains(observer.rows[0].BodyOut, `"content":"done"`) {
		t.Fatal("the observer did not receive its full masked request and response")
	}
	bucket.mu.Lock()
	defer bucket.mu.Unlock()
	var archive Archived
	if err := json.Unmarshal(bucket.objs["archive/"+got.Archive+".json"], &archive); err != nil {
		t.Fatal(err)
	}
	if archive.Call.Status != w.Code || !strings.Contains(archive.Request.Body, tail) || strings.Contains(archive.Request.Body, secret) || !strings.Contains(archive.Response.Body, `"content":"done"`) {
		t.Fatal("the background archive did not preserve its whole scrubbed bodies")
	}
}

func TestCanceledRecordReleasesDeferredObserverMask(t *testing.T) {
	fresh(t)
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	plain := []byte(strings.Repeat("p", callBodyLimit+1))
	masked := &laterMasked{ctx: context.WithoutCancel(ctx), plain: plain}
	call := Call{Status: usage.StatusCanceled, Error: usage.AgentCanceled, maskIn: masked}
	call.RequestBody, call.RequestTruncated = captureRequestBody(plain)
	s := &Server{}
	s.record(call)
	got := s.Recent()[0]
	if got.maskIn != nil || !got.Canceled || got.RequestBody != call.RequestBody || !got.RequestTruncated {
		t.Fatal("the canceled call retained the deferred masker or changed its preview")
	}
	if call.maskIn != masked || call.maskIn.ctx.Err() != nil || len(call.maskIn.plain) != len(plain) {
		t.Fatal("recording the call released the original observer's data")
	}
}
