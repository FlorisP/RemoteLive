package main

import (
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestUpdates(t *testing.T) {
	dir := t.TempDir()
	hash := strings.Repeat("a", 64)
	apk := filepath.Join(dir, "hidden.apk")
	if err := os.WriteFile(apk, []byte("test"), 0600); err != nil {
		t.Fatal(err)
	}
	entries := []localBuild{{buildInfo{"com.tanoshimobile.game", "My game", 42, 4, hash}, apk}}
	data, _ := json.Marshal(entries)
	os.WriteFile(filepath.Join(dir, "updates.json"), data, 0600)
	for _, tc := range []struct {
		path   string
		header bool
		code   int
	}{
		{"/updates", false, 404}, {"/updates", true, 200}, {"/updates/" + hash, true, 200}, {"/updates/../hidden.apk", true, 404}, {"/updates/" + hash, false, 404}} {
		req := httptest.NewRequest("GET", tc.path, nil)
		if tc.header {
			req.Header.Set("X-RemoteLive-App", "1")
		}
		w := httptest.NewRecorder()
		serveUpdates(w, req, dir)
		if w.Code != tc.code || strings.Contains(w.Body.String(), "hidden.apk") {
			t.Fatal(tc, w.Body.String())
		}
		if w.Code == 200 && tc.path == "/updates" && !strings.Contains(w.Body.String(), "com.tanoshimobile.game") {
			t.Fatal("missing entry")
		}
		if w.Code == 200 && tc.path != "/updates" && w.Body.String() != "test" {
			t.Fatal("wrong file")
		}
	}
}

func TestAppsRequireNewClient(t *testing.T) {
	dir := t.TempDir()
	os.Mkdir(filepath.Join(dir, "apps"), 0700)
	os.WriteFile(filepath.Join(dir, "updates.json"), []byte("[]"), 0600)
	os.WriteFile(filepath.Join(dir, "apps", "index.json"), []byte(`[{"id":"test.app","path":"private.apk"}]`), 0600)
	for _, client := range []string{"1", "2"} {
		req := httptest.NewRequest("GET", "/updates", nil)
		req.Header.Set("X-RemoteLive-App", client)
		w := httptest.NewRecorder()
		serveUpdates(w, req, dir)
		if w.Code != 200 || strings.Contains(w.Body.String(), "private.apk") || strings.Contains(w.Body.String(), "test.app") != (client == "2") {
			t.Fatal(client, w.Body.String())
		}
	}
}

func TestReleaseTriggers(t *testing.T) {
	count := 0
	gate := make(chan struct{})
	c := releaseChecks{scan: func() { count++; <-gate }}
	for _, test := range []struct{ path, version string }{{"/updates", ""}, {"/updates", "1"}, {"/updates/abc", "2"}} {
		req := httptest.NewRequest("GET", test.path, nil)
		req.Header.Set("X-RemoteLive-App", test.version)
		c.onRequest(req)
		if c.running != nil {
			t.Fatal("unwanted check")
		}
	}
	done := c.start()
	if done == nil || c.start() != done {
		t.Fatal("duplicate startup check")
	}
	close(gate)
	<-done
	req := httptest.NewRequest("GET", "/updates", nil)
	req.Header.Set("X-RemoteLive-App", "2")
	c.onRequest(req)
	if count != 1 {
		t.Fatal("cache ignored")
	}
	c.next = time.Now().Add(-time.Second)
	c.onRequest(req)
	if count != 2 {
		t.Fatal("phone request did not refresh")
	}
}
