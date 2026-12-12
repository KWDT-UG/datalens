package main

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"testing"
	"time"
)

func TestSupervisorProcessHelper(t *testing.T) {
	if os.Getenv("DATALENS_SUPERVISOR_TEST_HELPER") != "1" {
		return
	}
	for i, arg := range os.Args {
		if arg == "--supervisor-test--" {
			os.Args = append([]string{"datalens-log"}, os.Args[i+1:]...)
			main()
			return
		}
	}
	os.Exit(99)
}
func processCommand(t *testing.T, args ...string) *exec.Cmd {
	t.Helper()
	ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
	t.Cleanup(cancel)
	commandArgs := append([]string{"-test.run=^TestSupervisorProcessHelper$", "--", "--supervisor-test--"}, args...)
	cmd := exec.CommandContext(ctx, os.Args[0], commandArgs...)
	cmd.Env = append(os.Environ(), "DATALENS_SUPERVISOR_TEST_HELPER=1")
	return cmd
}
func assertExit(t *testing.T, cmd *exec.Cmd, want int) {
	t.Helper()
	err := cmd.Wait()
	if cmd.ProcessState == nil || cmd.ProcessState.ExitCode() != want {
		t.Fatalf("exit got %v (%v), want %d", cmd.ProcessState, err, want)
	}
}
func waitForFile(t *testing.T, path string) {
	t.Helper()
	deadline := time.Now().Add(4 * time.Second)
	for time.Now().Before(deadline) {
		if _, err := os.Stat(path); err == nil {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("child did not become ready")
}
func TestClosedStdoutPreservesChildCompletionAndExit(t *testing.T) {
	marker := filepath.Join(t.TempDir(), "completed")
	cmd := processCommand(t, "backend", "--", "/bin/sh", "-c", `echo PRIVATE_CANARY >&2; sleep 0.15; echo done > "$1"; exit 31`, "sh", marker)
	reader, writer, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	reader.Close()
	defer writer.Close()
	cmd.Stdout = writer
	if err = cmd.Start(); err != nil {
		t.Fatal(err)
	}
	assertExit(t, cmd, 31)
	if _, err = os.Stat(marker); err != nil {
		t.Fatal("sink failure interrupted child", err)
	}
}
func TestBlockedStdoutHasBoundedCompletion(t *testing.T) {
	marker := filepath.Join(t.TempDir(), "completed")
	cmd := processCommand(t, "backend", "--", "/bin/sh", "-c", `i=0; while [ "$i" -lt 6000 ]; do echo PRIVATE_CANARY; i=$((i+1)); done; echo done > "$1"; exit 27`, "sh", marker)
	reader, writer, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	defer writer.Close()
	cmd.Stdout = writer
	if err = cmd.Start(); err != nil {
		t.Fatal(err)
	}
	assertExit(t, cmd, 27)
	if _, err = os.Stat(marker); err != nil {
		t.Fatal("backpressure interrupted child", err)
	}
}
func TestShellStartupTerminationStopsStartupChild(t *testing.T) {
	if runtime.GOOS != "linux" {
		t.Skip("Linux container entrypoint recognition uses procfs")
	}
	dir := t.TempDir()
	ready := filepath.Join(dir, "ready")
	stopped := filepath.Join(dir, "stopped")
	script := `trap 'exit 43' TERM; sh -c 'trap '\''echo stopped > "$2"; exit 0'\'' TERM; echo ready > "$1"; while :; do sleep 0.05; done' sh "$1" "$2" & wait`
	cmd := processCommand(t, "backend", "--", "/bin/sh", "-c", script, "sh", ready, stopped)
	var output bytes.Buffer
	cmd.Stdout = &output
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	waitForFile(t, ready)
	if err := cmd.Process.Signal(syscall.SIGTERM); err != nil {
		t.Fatal(err)
	}
	assertExit(t, cmd, 43)
	if _, err := os.Stat(stopped); err != nil {
		t.Fatal("startup subprocess did not receive stop signal", err)
	}
	if strings.Contains(output.String(), "PRIVATE_CANARY") {
		t.Fatal("raw output escaped")
	}
}
func TestNativeInvalidArgumentAndStartFailureNeverLeak(t *testing.T) {
	for _, args := range [][]string{
		{"backend", "--", "/bin/sh", "-c", "echo 'invalid workers PRIVATE_CANARY secret@example.test' >&2; exit 2"},
		{"backend", "--", "/PRIVATE_CANARY-secret@example.test/nonexistent"},
		{"backend", "PRIVATE_CANARY-secret@example.test"},
	} {
		cmd := processCommand(t, args...)
		var output bytes.Buffer
		cmd.Stdout = &output
		cmd.Stderr = &output
		if err := cmd.Run(); err == nil {
			t.Fatal("expected failure")
		}
		if strings.Contains(output.String(), "PRIVATE_CANARY") || strings.Contains(output.String(), "secret@example.test") {
			t.Fatal("raw failure escaped", output.String())
		}
		if !strings.Contains(output.String(), `"event":"server.error"`) {
			t.Fatal("missing fixed diagnostic", output.String())
		}
	}
}

// The simulated server is an executable master with a separate process group
// member. The master handles TERM and confirms the worker was not signaled first.
func TestMasterProcessHelper(t *testing.T) {
	mode := os.Getenv("DATALENS_MASTER_TEST_HELPER")
	if mode == "" {
		return
	}
	signals := make(chan os.Signal, 1)
	signal.Notify(signals, syscall.SIGTERM)
	if mode == "worker" {
		os.WriteFile(os.Getenv("DATALENS_WORKER_READY"), []byte("ready"), 0600)
		<-signals
		os.WriteFile(os.Getenv("DATALENS_WORKER_SIGNALED"), []byte("term"), 0600)
		os.Exit(0)
	}
	child := exec.Command(os.Args[0], "-test.run=^TestMasterProcessHelper$")
	child.Env = append(os.Environ(), "DATALENS_MASTER_TEST_HELPER=worker")
	child.Stdout = os.Stdout
	child.Stderr = os.Stderr
	if child.Start() != nil {
		os.Exit(90)
	}
	<-signals
	time.Sleep(100 * time.Millisecond)
	if _, err := os.Stat(os.Getenv("DATALENS_WORKER_SIGNALED")); err == nil {
		os.Exit(91)
	}
	os.Exit(38)
}
func TestExecMasterReceivesSignalWithoutSignalingWorker(t *testing.T) {
	dir := t.TempDir()
	ready := filepath.Join(dir, "ready")
	signaled := filepath.Join(dir, "signaled")
	cmd := processCommand(t, "postgres", "--", "/bin/sh", "-c", `exec "$1" -test.run=^TestMasterProcessHelper$`, "sh", os.Args[0])
	cmd.Env = append(cmd.Env, "DATALENS_MASTER_TEST_HELPER=master", "DATALENS_WORKER_READY="+ready, "DATALENS_WORKER_SIGNALED="+signaled)
	var output bytes.Buffer
	cmd.Stdout = &output
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	waitForFile(t, ready)
	if err := cmd.Process.Signal(syscall.SIGTERM); err != nil {
		t.Fatal(err)
	}
	assertExit(t, cmd, 38)
}

func TestEveryStructuredComponentReconstructsOnlySafeFields(t *testing.T) {
	for _, fixture := range []struct{ service, component, event string }{
		{"backend", "django", "auth.authentication.failed"},
		{"backend", "gunicorn", "server.error"},
		{"frontend", "nginx", "http.ingress.completed"},
		{"postgres", "postgresql", "database.native"},
	} {
		t.Run(fixture.component, func(t *testing.T) {
			input := `{"schema_version":1,"service":"` + fixture.service + `","component":"` + fixture.component + `","event":"` + fixture.event + `","message":"PRIVATE_CANARY","body":"PRIVATE_CANARY","password":"PRIVATE_CANARY","environment":"PRIVATE_CANARY","version":"PRIVATE_CANARY","request_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","route":"PRIVATE_CANARY","error_type":"PRIVATE_CANARY","sqlstate":"PRIVATE_CANARY"}`
			p := sanitize([]byte(input), fixture.service, true)
			raw, err := json.Marshal(p)
			if err != nil {
				t.Fatal(err)
			}
			if strings.Contains(string(raw), "PRIVATE_CANARY") {
				t.Fatal("structured free text escaped", string(raw))
			}
			if fixture.service == "postgres" {
				if _, ok := p["request_id"]; ok {
					t.Fatal("postgres request ID fabricated")
				}
			} else if p["request_id"] != "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" {
				t.Fatal("request correlation lost")
			}
			if p["event"] != fixture.event || p["component"] != fixture.component {
				t.Fatal("valid structured path was not reconstructed", p)
			}
		})
	}
}

func TestSignalChildExitPreservesShellStatus(t *testing.T) {
	cmd := processCommand(t, "backend", "--", "/bin/sh", "-c", "kill -TERM $$")
	var output bytes.Buffer
	cmd.Stdout = &output
	cmd.Stderr = &output
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	assertExit(t, cmd, 128+int(syscall.SIGTERM))
}
