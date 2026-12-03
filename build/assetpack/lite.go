package main

import (
	"bytes"
	"fmt"
)

// Only the decorative masking demonstration is omitted. The masking
// implementation, page, settings, translations and plugin kernel stay.
// Source assets are left intact so an upstream merge has a small diff.
var liteOmit = map[string]bool{
	"plugins/redact/xq_dark.jpg":   true,
	"plugins/redact/xq_light.jpg":  true,
	"plugins/redact/xq_dark.webm":  true,
	"plugins/redact/xq_light.webm": true,
}

func liteAsset(name string, b []byte) ([]byte, error) {
	switch name {
	case "index.html":
		from := []byte("<script src=\"plugins/redact/demo.js\"></script>\n")
		if bytes.Count(b, from) != 1 {
			return nil, fmt.Errorf("lite assets: %s demonstration loader changed upstream; review before packing", name)
		}
		return b, nil
	case "plugins/redact/demo.js":
		// The request-details page reads this lexical variable even when
		// no demonstration is open. Retain its inert state, not the video
		// player, listeners or animation loop.
		if !bytes.Contains(b, []byte("let xqd = null;")) {
			return nil, fmt.Errorf("lite assets: %s demonstration state changed upstream; review before packing", name)
		}
		return []byte("// Inert state used by masking request details.\nlet xqd = null;\n"), nil
	case "plugins/redact/client.js":
		from := []byte("  <section class=\"msk-demo\" id=\"maskDemo\" data-no-pii>")
		if bytes.Count(b, from) != 1 {
			return nil, fmt.Errorf("lite assets: %s demonstration markup changed upstream; review before packing", name)
		}
		start := bytes.Index(b, from)
		end := bytes.Index(b[start:], []byte("  </section>\n"))
		if end < 0 {
			return nil, fmt.Errorf("lite assets: %s demonstration is not closed", name)
		}
		// page.js also hides this id when opening a masked request. Keep
		// its inert anchor, with no button, image, video or event listener.
		out := append(bytes.Clone(b[:start]), []byte("  <section id=\"maskDemo\" hidden style=\"display:none\"></section>\n")...)
		return append(out, b[start+end+len("  </section>\n"):]...), nil
	}
	return liteAnimationAsset(name, b)
}
