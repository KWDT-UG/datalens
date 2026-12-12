// datalens-log is a container entrypoint, not a free-text redaction filter.
package main

import (
	"bytes"
	_ "embed"
	"encoding/json"
	"io"
	"math"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
)

//go:embed contract.json
var contractBytes []byte
var contract struct {
	Messages   map[string]string   `json:"messages"`
	Components map[string][]string `json:"components"`
	Routes     []string            `json:"routes"`
	Errors     []string            `json:"errors"`
}

const maxLine = 65536

var ridRE = regexp.MustCompile(`^[0-9a-f]{32}$`)
var sqlRE = regexp.MustCompile(`^[0-9A-Z]{5}$`)
var versionRE = regexp.MustCompile(`^(v[A-Za-z0-9_.-]{0,127}|sha-[0-9a-f]{40}|logging-vm-check)$`)
var pgRE = regexp.MustCompile(`^\d{4}-\d{2}-\d{2} [0-9:.]+ [A-Za-z0-9:+-]+ \[[0-9]+\] (?:(?P<state>[0-9A-Z]{5}) )?(LOG|INFO|NOTICE|WARNING|ERROR|FATAL|PANIC):`)
var nginxRE = regexp.MustCompile(`^\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2} \[(debug|info|notice|warn|error|crit|alert|emerg)\]`)
var upstreamRE = regexp.MustCompile(`^[1-5][0-9]{2}([,:] ?[1-5][0-9]{2})*$`)
var upstreamTimeRE = regexp.MustCompile(`^[0-9]+\.[0-9]+([,:] ?[0-9]+\.[0-9]+)*$`)

func init() {
	if json.Unmarshal(contractBytes, &contract) != nil {
		os.Exit(70)
	}
}
func includes(items []string, s string) bool {
	for _, v := range items {
		if s == v {
			return true
		}
	}
	return false
}
func text(v any) string { s, _ := v.(string); return s }
func number(v any) (float64, bool) {
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	f, e := n.Float64()
	return f, e == nil && !math.IsNaN(f) && !math.IsInf(f, 0)
}
func base(service, event, component, level string) map[string]any {
	env := os.Getenv("DATALENS_ENVIRONMENT")
	if !includes([]string{"production", "staging", "development", "test"}, env) {
		env = "production"
	}
	p := map[string]any{"schema_version": 1, "timestamp": time.Now().UTC().Format(time.RFC3339Nano), "service": service, "component": component, "level": level, "event": event, "message": contract.Messages[event], "environment": env}
	if version := os.Getenv("APP_VERSION"); versionRE.MatchString(version) {
		p["version"] = version
	}
	return p
}
func diagnostic(service string, stderr bool) map[string]any {
	event, component := "server.error", "gunicorn"
	if service == "frontend" {
		event, component = "nginx.native", "nginx"
	}
	if service == "postgres" {
		event, component = "database.native", "postgresql"
	}
	level := "INFO"
	if stderr {
		level = "ERROR"
	}
	return base(service, event, component, level)
}
func sanitize(line []byte, service string, stderr bool) map[string]any {
	p := diagnostic(service, stderr)
	var input map[string]any
	decoder := json.NewDecoder(bytes.NewReader(line))
	decoder.UseNumber()
	err := decoder.Decode(&input)
	var extra any
	complete := decoder.Decode(&extra) == io.EOF
	schema, ok := number(input["schema_version"])
	event, component := text(input["event"]), text(input["component"])
	validComponent := (service == "backend" && includes([]string{"django", "gunicorn"}, component)) || (service == "frontend" && component == "nginx") || (service == "postgres" && component == "postgresql")
	if err == nil && complete && ok && schema == 1 && text(input["service"]) == service && validComponent && includes(contract.Components[event], component) {
		p = base(service, event, component, "INFO")
		if level := text(input["level"]); includes([]string{"INFO", "WARNING", "ERROR", "CRITICAL"}, level) {
			p["level"] = level
		}
		if ts, e := time.Parse(time.RFC3339Nano, text(input["timestamp"])); e == nil {
			p["timestamp"] = ts.UTC().Format(time.RFC3339Nano)
		}
		if service != "postgres" {
			if rid := text(input["request_id"]); ridRE.MatchString(rid) {
				p["request_id"] = rid
			}
			if method := text(input["method"]); includes([]string{"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT", "OTHER"}, method) {
				p["method"] = method
			}
			if route := text(input["route"]); includes(contract.Routes, route) {
				p["route"] = route
			}
			if n, yes := number(input["status_code"]); yes && n == math.Trunc(n) && n >= 100 && n <= 599 {
				p["status_code"] = int(n)
			}
			for _, field := range []string{"duration_ms", "duration_seconds"} {
				if n, yes := number(input[field]); yes && n >= 0 && n <= 3600000 {
					p[field] = n
				}
			}
			if kind := text(input["error_type"]); includes(contract.Errors, kind) {
				p["error_type"] = kind
			}
		}
		if state := text(input["sqlstate"]); sqlRE.MatchString(state) {
			p["sqlstate"] = state
		}
		for field, pattern := range map[string]*regexp.Regexp{"upstream_status": upstreamRE, "upstream_duration_seconds": upstreamTimeRE} {
			if s := text(input[field]); len(s) <= 128 && pattern.MatchString(s) {
				p[field] = s
			}
		}
		return p
	}
	if service == "postgres" {
		if m := pgRE.FindSubmatch(line); m != nil {
			state, level := string(m[1]), string(m[2])
			p["level"] = "INFO"
			if level == "WARNING" {
				p["level"] = "WARNING"
			}
			if level == "ERROR" || level == "FATAL" {
				p["level"] = "ERROR"
			}
			if level == "PANIC" {
				p["level"] = "CRITICAL"
			}
			if sqlRE.MatchString(state) {
				p["sqlstate"] = state
			}
			event := map[string]string{"40P01": "database.deadlock", "28P01": "database.authentication.failed", "22P02": "database.input.rejected", "23505": "database.constraint.failed", "23503": "database.constraint.failed", "23514": "database.constraint.failed", "23502": "database.constraint.failed"}[state]
			tail := strings.TrimSpace(string(line[len(m[0]):]))
			if strings.HasPrefix(tail, "starting PostgreSQL ") {
				event = "database.starting"
			}
			if tail == "database system is ready to accept connections" {
				event = "database.ready"
			}
			if tail == "database system is shut down" {
				event = "database.stopped"
			}
			if event != "" {
				p["event"] = event
				p["message"] = contract.Messages[event]
			}
		}
	}
	if service == "frontend" {
		if m := nginxRE.FindSubmatch(line); m != nil {
			p["level"] = map[string]string{"debug": "INFO", "info": "INFO", "notice": "INFO", "warn": "WARNING", "error": "ERROR", "crit": "CRITICAL", "alert": "CRITICAL", "emerg": "CRITICAL"}[string(m[1])]
		}
	}
	return p
}

type frameWriter struct {
	mu      sync.Mutex
	service string
	stderr  bool
	buf     []byte
	discard bool
	emit    func(map[string]any)
}

func newFrameWriter(service string, stderr bool, emit func(map[string]any)) *frameWriter {
	return &frameWriter{service: service, stderr: stderr, emit: emit}
}
func (w *frameWriter) Write(data []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	size := len(data)
	for _, b := range data {
		if b == '\n' {
			if w.discard {
				w.emit(diagnostic(w.service, w.stderr))
			} else if len(w.buf) > 0 {
				w.emit(sanitize(w.buf, w.service, w.stderr))
			}
			w.buf = w.buf[:0]
			w.discard = false
			continue
		}
		if w.discard {
			continue
		}
		if len(w.buf) == maxLine {
			w.buf = w.buf[:0]
			w.discard = true
			continue
		}
		w.buf = append(w.buf, b)
	}
	return size, nil
}
func (w *frameWriter) finish() {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.discard {
		w.emit(diagnostic(w.service, w.stderr))
	} else if len(w.buf) > 0 {
		w.emit(sanitize(w.buf, w.service, w.stderr))
	}
	w.buf = nil
	w.discard = false
}

type output struct {
	queue   chan map[string]any
	done    chan struct{}
	lost    atomic.Uint64
	service string
}

func newOutput(service string) *output {
	o := &output{queue: make(chan map[string]any, 256), done: make(chan struct{}), service: service}
	go func() {
		defer close(o.done)
		encoder := json.NewEncoder(os.Stdout)
		for p := range o.queue {
			if n := o.lost.Swap(0); n > 0 {
				d := diagnostic(service, true)
				d["event"] = "logging.dropped"
				d["message"] = contract.Messages["logging.dropped"]
				d["level"] = "WARNING"
				d["dropped_count"] = n
				if encoder.Encode(d) != nil {
					return
				}
			}
			if encoder.Encode(p) != nil {
				return
			}
		}
	}()
	return o
}
func (o *output) emit(p map[string]any) {
	select {
	case o.queue <- p:
	default:
		o.lost.Add(1)
	}
}
func (o *output) finish() {
	close(o.queue)
	select {
	case <-o.done:
	case <-time.After(2 * time.Second):
	}
}
func supervise(args []string) int {
	signal.Ignore(syscall.SIGPIPE)
	service := "backend"
	if len(args) > 0 && includes([]string{"backend", "frontend", "postgres"}, args[0]) {
		service = args[0]
	} else {
		return 64
	}
	o := newOutput(service)
	defer o.finish()
	if len(args) < 3 || args[1] != "--" {
		o.emit(diagnostic(service, true))
		return 64
	}
	signals := make(chan os.Signal, 16)
	signal.Notify(signals, syscall.SIGTERM, syscall.SIGINT, syscall.SIGQUIT, syscall.SIGHUP, syscall.SIGUSR1, syscall.SIGUSR2, syscall.SIGWINCH)
	defer signal.Stop(signals)
	cmd := exec.Command(args[2], args[3:]...)
	cmd.Stdin = os.Stdin
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.WaitDelay = 2 * time.Second
	out, errors := newFrameWriter(service, false, o.emit), newFrameWriter(service, true, o.emit)
	cmd.Stdout = out
	cmd.Stderr = errors
	if cmd.Start() != nil {
		o.emit(diagnostic(service, true))
		return 127
	}
	defer syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL)
	done := make(chan error, 1)
	go func() { done <- cmd.Wait() }()
	for {
		select {
		case sig := <-signals:
			target := cmd.Process.Pid
			if executable, err := os.Readlink("/proc/" + strconv.Itoa(target) + "/exe"); err == nil && includes([]string{"sh", "bash", "dash", "busybox"}, filepath.Base(executable)) {
				target = -target
			}
			_ = syscall.Kill(target, sig.(syscall.Signal))
		case <-done:
			out.finish()
			errors.finish()
			if state, yes := cmd.ProcessState.Sys().(syscall.WaitStatus); yes && state.Signaled() {
				return 128 + int(state.Signal())
			}
			return cmd.ProcessState.ExitCode()
		}
	}
}
func main() {
	code := 70
	func() {
		defer func() {
			if recover() != nil {
				o := newOutput("backend")
				o.emit(diagnostic("backend", true))
				o.finish()
			}
		}()
		code = supervise(os.Args[1:])
	}()
	os.Exit(code)
}
