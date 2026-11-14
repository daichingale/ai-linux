package job

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"

	"ailinux/usbwriter/internal/core"
	"ailinux/usbwriter/internal/drives"
)

const MiB = 1 << 20

type env struct {
	iso, hash, img string
	disk           drives.Disk
	opened         *int32
	closed         *int32
	dev            *core.FileDevice
}

func setup(t *testing.T) *env {
	t.Helper()
	dir := t.TempDir()
	b := make([]byte, 5*MiB+333)
	rand.Read(b)
	b[510], b[511] = 0x55, 0xAA
	iso := filepath.Join(dir, "ai-linux.iso")
	os.WriteFile(iso, b, 0o644)
	s := sha256.Sum256(b)
	e := &env{iso: iso, hash: hex.EncodeToString(s[:]), img: filepath.Join(dir, "disk.img"), opened: new(int32), closed: new(int32)}
	e.disk = drives.Disk{ID: "fake", Number: 7, Vendor: "Fake", Model: "USB", SizeBytes: 16 * MiB, SectorSize: 512, Bus: drives.BusUSB, Removable: true}
	return e
}

func (e *env) params(list []drives.Disk) Params {
	return Params{ISO: e.iso, Disk: e.disk, Block: MiB,
		List: func(string) ([]drives.Disk, error) { return list, nil },
		Open: func(d drives.Disk) (*Target, error) {
			atomic.AddInt32(e.opened, 1)
			fd, err := core.OpenFileDevice(e.img, 512, true, d.SizeBytes)
			if err != nil {
				return nil, err
			}
			e.dev = fd
			return &Target{Dev: fd, Close: func() { atomic.AddInt32(e.closed, 1); fd.Close() }}, nil
		}}
}

func TestRunSuccessWithSidecar(t *testing.T) {
	e := setup(t)
	os.WriteFile(e.iso+".sha256", []byte(e.hash+"  ai-linux.iso\n"), 0o644)
	res, err := Run(context.Background(), e.params([]drives.Disk{e.disk}))
	if err != nil {
		t.Fatal(err)
	}
	if !res.Verified || res.SHA256 != e.hash || res.Sidecar == "" {
		t.Fatalf("%+v", res)
	}
	if *e.opened != 1 || *e.closed != 1 {
		t.Fatal("open/close not balanced")
	}
	iso, _ := os.ReadFile(e.iso)
	raw, _ := os.ReadFile(e.img)
	if string(raw[:len(iso)]) != string(iso) {
		t.Fatal("content mismatch")
	}
}

func TestBadSidecarBlocksBeforeTouchingDisk(t *testing.T) {
	e := setup(t)
	os.WriteFile(e.iso+".sha256", []byte(strings.Repeat("0", 64)+"  ai-linux.iso\n"), 0o644)
	_, err := Run(context.Background(), e.params([]drives.Disk{e.disk}))
	if err == nil || !strings.Contains(err.Error(), "ISOが壊れています") {
		t.Fatalf("got %v", err)
	}
	if *e.opened != 0 {
		t.Fatal("disk was opened despite bad ISO")
	}
}

func TestSwappedDiskRefused(t *testing.T) {
	e := setup(t)
	other := e.disk
	other.Serial = "different"
	_, err := Run(context.Background(), e.params([]drives.Disk{other}))
	if err == nil || !strings.Contains(err.Error(), "見つかりません") || *e.opened != 0 {
		t.Fatalf("err=%v opened=%d", err, *e.opened)
	}
}

func TestDiskBecameIneligibleRefused(t *testing.T) {
	e := setup(t)
	now := e.disk
	now.IsSystem = true // 直前に条件が変わった
	_, err := Run(context.Background(), e.params([]drives.Disk{now}))
	if err == nil || !strings.Contains(err.Error(), "書き込めません") || *e.opened != 0 {
		t.Fatalf("err=%v opened=%d", err, *e.opened)
	}
}

func TestNonHybridISORefused(t *testing.T) {
	e := setup(t)
	os.WriteFile(e.iso, make([]byte, 2*MiB), 0o644)
	_, err := Run(context.Background(), e.params([]drives.Disk{e.disk}))
	if err == nil || *e.opened != 0 {
		t.Fatalf("err=%v", err)
	}
}

func TestVerifyFailureSurfaced(t *testing.T) {
	e := setup(t)
	p := e.params([]drives.Disk{e.disk})
	inner := p.Open
	p.Open = func(d drives.Disk) (*Target, error) {
		t, err := inner(d)
		if err == nil {
			t.Dev.(*core.FileDevice).CorruptAt = 3 * MiB
		}
		return t, err
	}
	res, err := Run(context.Background(), p)
	if err == nil || res.Verified || !strings.Contains(err.Error(), "検証に失敗") {
		t.Fatalf("err=%v res=%+v", err, res)
	}
	if *e.closed != 1 {
		t.Fatal("target not closed after failure")
	}
}

func TestCancelClosesTarget(t *testing.T) {
	e := setup(t)
	ctx, cancel := context.WithCancel(context.Background())
	p := e.params([]drives.Disk{e.disk})
	p.Progress = func(pr core.Progress) {
		if pr.Phase == core.PhaseWrite && pr.Done >= 2*MiB {
			cancel()
		}
	}
	_, err := Run(ctx, p)
	if !errors.Is(err, core.ErrCanceled) || *e.closed != 1 {
		t.Fatalf("err=%v closed=%d", err, *e.closed)
	}
}

func TestOpenFailureReported(t *testing.T) {
	e := setup(t)
	p := e.params([]drives.Disk{e.disk})
	p.Open = func(drives.Disk) (*Target, error) { return nil, errors.New("使用中です") }
	if _, err := Run(context.Background(), p); err == nil || !strings.Contains(err.Error(), "使用中") {
		t.Fatal(err)
	}
}
