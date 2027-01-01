package main

import (
	"encoding/json"
	"log"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

type buildInfo struct {
	ID      string `json:"id"`
	Name    string `json:"name"`
	Version int64  `json:"version"`
	Size    int64  `json:"size"`
	Hash    string `json:"hash"`
}
type localBuild struct {
	buildInfo
	Path string `json:"path"`
}

// Merge overlapping phone checks. A slow download must not block the cached catalog.
type releaseChecks struct {
	mu      sync.Mutex
	running chan struct{}
	next    time.Time
	scan    func()
}

func (c *releaseChecks) start() <-chan struct{} {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.running != nil {
		return c.running
	}
	if time.Now().Before(c.next) {
		return nil
	}
	done := make(chan struct{})
	c.running = done
	go func() {
		c.scan()
		c.mu.Lock()
		c.next = time.Now().Add(5 * time.Minute)
		c.running = nil
		close(done)
		c.mu.Unlock()
	}()
	return done
}

func scanReleases(dir string) {
	apps := filepath.Join(dir, "apps")
	if _, err := os.Stat(filepath.Join(apps, "config.json")); err != nil {
		return
	}
	cmd := exec.Command(filepath.Join(dir, "env", "Scripts", "pythonw.exe"), "-I", "previews/github_apps.py")
	if out, err := os.OpenFile(filepath.Join(apps, "private.log"), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0600); err == nil {
		defer out.Close()
		cmd.Stdout, cmd.Stderr = out, out
	}
	if err := cmd.Run(); err != nil {
		log.Printf("Release check: %v", err)
	}
}

func (c *releaseChecks) onRequest(r *http.Request) {
	if r.URL.Path != "/updates" || r.Header.Get("X-RemoteLive-App") != "2" {
		return
	}
	if done := c.start(); done != nil {
		select {
		case <-done:
		case <-r.Context().Done():
		case <-time.After(10 * time.Second):
		}
	}
}

func watchBuilds(dir string) {
	for {
		cmd := exec.Command(filepath.Join(dir, "env", "Scripts", "pythonw.exe"), "-I", "previews/updates.py")
		if err := cmd.Run(); err != nil {
			log.Printf("Update index: %v", err)
		}
		time.Sleep(30 * time.Second)
	}
}

// Called after the gateway checks host, method and Tailscale owner.
func serveUpdates(w http.ResponseWriter, r *http.Request, dir string) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	client := r.Header.Get("X-RemoteLive-App")
	if client != "1" && client != "2" {
		http.NotFound(w, r)
		return
	}
	var entries []localBuild
	data, err := os.ReadFile(filepath.Join(dir, "updates.json"))
	if err != nil || json.Unmarshal(data, &entries) != nil {
		http.Error(w, "Builds unavailable", 503)
		return
	}
	if client == "2" {
		var apps []localBuild
		extra, err := os.ReadFile(filepath.Join(dir, "apps", "index.json"))
		if err == nil && json.Unmarshal(extra, &apps) == nil {
			entries = append(entries, apps...)
		}
	}
	if r.URL.Path == "/updates" {
		items := make([]buildInfo, 0, len(entries))
		for _, entry := range entries {
			items = append(items, entry.buildInfo)
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(items)
		return
	}
	for _, entry := range entries {
		if len(entry.Hash) != 64 || r.URL.Path != "/updates/"+entry.Hash || !strings.HasSuffix(entry.Path, ".apk") {
			continue
		}
		f, err := os.Open(entry.Path)
		if err != nil {
			break
		}
		defer f.Close()
		info, err := f.Stat()
		if err != nil || info.Size() != entry.Size || !info.Mode().IsRegular() {
			break
		}
		w.Header().Set("Content-Type", "application/vnd.android.package-archive")
		http.ServeContent(w, r, "game.apk", info.ModTime(), f)
		return
	}
	http.NotFound(w, r)
}
