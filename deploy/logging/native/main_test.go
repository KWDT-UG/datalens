package main

import (
	"bytes"
	"encoding/json"
	"strings"
	"testing"
)

func TestNativeAndStructuredPrivacy(t *testing.T) {
	for _, service := range []string{"backend", "frontend", "postgres"} {
		for _, input := range []string{"password=private@example.test", "2026-12-12 12:00:00.000 UTC [1] 22P02 ERROR: private@example.test", `{"schema_version":1,"service":"` + service + `","component":"nginx","event":"http.ingress.completed","message":"private@example.test","request_id":"bad-private@example.test","route":"/private@example.test","version":"private@example.test","body":"private@example.test"}`} {
			p := sanitize([]byte(input), service, true)
			raw, _ := json.Marshal(p)
			if bytes.Contains(raw, []byte("private@example.test")) {
				t.Fatal("private input survived", service)
			}
		}
	}
}

func TestStructuredFieldsAndZero(t *testing.T) {
	base := `{"schema_version":1,"service":"backend","component":"django","event":"auth.authentication.failed","request_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","route":"api/v1/communities/$","body":"PRIVATE"%s}`
	for _, fragment := range []string{"", `,"duration_ms":null`, `,"duration_ms":"12.5"`, `,"duration_ms":true`, `,"duration_ms":0`} {
		input := strings.Replace(base, "%s", fragment, 1)
		p := sanitize([]byte(input), "backend", false)
		_, present := p["duration_ms"]
		if present != strings.HasSuffix(fragment, ":0") {
			t.Fatal("invalid timing presence", fragment, p)
		}
		if p["request_id"] != "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" {
			t.Fatal("lost safe correlation")
		}
		if _, ok := p["body"]; ok {
			t.Fatal("body survived")
		}
	}
}

func TestFramingDropsOversizeThroughNewline(t *testing.T) {
	var records []map[string]any
	w := newFrameWriter("frontend", false, func(p map[string]any) { records = append(records, p) })
	_, _ = w.Write([]byte(strings.Repeat("P", maxLine+1)))
	_, _ = w.Write([]byte(`{"schema_version":1,"service":"frontend","component":"nginx","event":"http.ingress.completed","request_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}` + "\n"))
	_, _ = w.Write([]byte("partial-private@example.test"))
	w.finish()
	if len(records) != 2 {
		t.Fatal("expected oversized and partial diagnostic", len(records))
	}
	for _, p := range records {
		if _, ok := p["request_id"]; ok {
			t.Fatal("oversized suffix trusted")
		}
	}
}

func TestUnapprovedVersionMetadataIsOmitted(t *testing.T) {
	t.Setenv("APP_VERSION", "PRIVATE_TOKEN_NEVER_LOG")
	p := sanitize([]byte("native"), "backend", true)
	if _, ok := p["version"]; ok {
		t.Fatal("unapproved version survived")
	}
}
