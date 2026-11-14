package core

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func mkISO(t *testing.T, dir string, size int, name string) (string, string) {
	t.Helper()
	b := make([]byte, size)
	rand.Read(b)
	b[510], b[511] = 0x55, 0xAA // isohybrid の MBR 署名
	p := filepath.Join(dir, name)
	if err := os.WriteFile(p, b, 0o644); err != nil {
		t.Fatal(err)
	}
	s := sha256.Sum256(b)
	return p, hex.EncodeToString(s[:])
}

func strictDev(t *testing.T, size int64) *FileDevice {
	t.Helper()
	d, err := OpenFileDevice(filepath.Join(t.TempDir(), "disk.img"), 512, true, size)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { d.Close() })
	return d
}

func TestWriteVerifyRoundTrip(t *testing.T) {
	// ISOサイズがブロック・セクタのどちらの倍数でもないケースを含める
	for _, sz := range []int{512, 1000, 4096, 5<<20 + 777, 9<<20 + 512} {
		dir := t.TempDir()
		iso, want := mkISO(t, dir, sz, "a.iso")
		dev := strictDev(t, 16<<20)
		f, _ := os.Open(iso)
		var phases = map[Phase]bool{}
		o := Options{BlockSize: 1 << 20, WipeTail: true, OnProgress: func(p Progress) { phases[p.Phase] = true }}
		got, err := WriteImage(context.Background(), f, int64(sz), dev, o)
		f.Close()
		if err != nil {
			t.Fatalf("size %d: %v", sz, err)
		}
		if got != want {
			t.Fatalf("size %d: hash %s != %s", sz, got, want)
		}
		if err := VerifyImage(context.Background(), dev, int64(sz), want, o); err != nil {
			t.Fatalf("size %d verify: %v", sz, err)
		}
		// デバイス先頭がISOと同一、パディングはゼロ
		raw, _ := os.ReadFile(dev.f.Name())
		orig, _ := os.ReadFile(iso)
		if !bytes.Equal(raw[:sz], orig) {
			t.Fatalf("size %d: device content differs", sz)
		}
		pad := (sz + 511) / 512 * 512
		for _, c := range raw[sz:pad] {
			if c != 0 {
				t.Fatalf("size %d: padding not zero", sz)
			}
		}
		if !phases[PhaseWrite] || !phases[PhaseVerify] {
			t.Fatalf("progress phases missing: %v", phases)
		}
	}
}

func TestTailWipeClearsStaleGPTBackup(t *testing.T) {
	iso, _ := mkISO(t, t.TempDir(), 3<<20, "a.iso")
	dev := strictDev(t, 16<<20)
	junk := bytes.Repeat([]byte{0xEE}, 1<<20)
	dev.f.WriteAt(junk, 15<<20)
	f, _ := os.Open(iso)
	defer f.Close()
	if _, err := WriteImage(context.Background(), f, 3<<20, dev, Options{WipeTail: true}); err != nil {
		t.Fatal(err)
	}
	raw, _ := os.ReadFile(dev.f.Name())
	if !bytes.Equal(raw[15<<20:], make([]byte, 1<<20)) {
		t.Fatal("tail not wiped")
	}
}

func TestVerifyDetectsCorruption(t *testing.T) {
	iso, want := mkISO(t, t.TempDir(), 6<<20, "a.iso")
	dev := strictDev(t, 16<<20)
	dev.CorruptAt = 5<<20 + 123 // 書き込み時に1バイト化ける不良メモリ
	f, _ := os.Open(iso)
	defer f.Close()
	o := Options{BlockSize: 1 << 20}
	got, err := WriteImage(context.Background(), f, 6<<20, dev, o)
	if err != nil {
		t.Fatal(err) // 書き込み自体は成功したように見える
	}
	if got != want {
		t.Fatal("source hash wrong")
	}
	err = VerifyImage(context.Background(), dev, 6<<20, want, o)
	if err == nil || !strings.Contains(err.Error(), "一致しません") {
		t.Fatalf("corruption not detected: %v", err)
	}
}

func TestWriteFailureReported(t *testing.T) {
	iso, _ := mkISO(t, t.TempDir(), 6<<20, "a.iso")
	dev := strictDev(t, 16<<20)
	dev.FailAfter = 3
	f, _ := os.Open(iso)
	defer f.Close()
	_, err := WriteImage(context.Background(), f, 6<<20, dev, Options{BlockSize: 1 << 20})
	if err == nil || !strings.Contains(err.Error(), "書き込みに失敗") {
		t.Fatalf("want write failure, got %v", err)
	}
}

func TestDeviceTooSmall(t *testing.T) {
	iso, _ := mkISO(t, t.TempDir(), 3<<20, "a.iso")
	dev := strictDev(t, 2<<20)
	f, _ := os.Open(iso)
	defer f.Close()
	_, err := WriteImage(context.Background(), f, 3<<20, dev, Options{})
	if err == nil || !strings.Contains(err.Error(), "容量が足りません") {
		t.Fatalf("got %v", err)
	}
}

type cancelDev struct {
	*FileDevice
	cancel func()
	after  int
	n      int
}

func (c *cancelDev) WriteAt(p []byte, off int64) (int, error) {
	c.n++
	if c.n == c.after {
		c.cancel()
	}
	return c.FileDevice.WriteAt(p, off)
}

func TestCancelStopsWriting(t *testing.T) {
	iso, _ := mkISO(t, t.TempDir(), 12<<20, "a.iso")
	fd := strictDev(t, 16<<20)
	ctx, cancel := context.WithCancel(context.Background())
	dev := &cancelDev{FileDevice: fd, cancel: cancel, after: 3}
	f, _ := os.Open(iso)
	defer f.Close()
	_, err := WriteImage(ctx, f, 12<<20, dev, Options{BlockSize: 1 << 20, WipeTail: true})
	if !errors.Is(err, ErrCanceled) {
		t.Fatalf("want ErrCanceled, got %v", err)
	}
	if dev.n >= 12 {
		t.Fatalf("kept writing after cancel (%d writes)", dev.n)
	}
}

func TestStrictDeviceRejectsUnaligned(t *testing.T) {
	dev := strictDev(t, 1<<20)
	buf := AlignedBuf(4096, 4096)
	if _, err := dev.WriteAt(buf[:100], 0); err == nil {
		t.Fatal("unaligned length accepted")
	}
	if _, err := dev.WriteAt(buf[:512], 100); err == nil {
		t.Fatal("unaligned offset accepted")
	}
	if _, err := dev.WriteAt(buf[1:513], 0); err == nil {
		t.Fatal("unaligned memory accepted")
	}
	if _, err := dev.WriteAt(buf[:512], 0); err != nil {
		t.Fatal(err)
	}
	if _, err := dev.WriteAt(buf[:4096], 1<<20); err == nil {
		t.Fatal("write past end accepted")
	}
}

func TestHashFileAndSidecar(t *testing.T) {
	dir := t.TempDir()
	iso, want := mkISO(t, dir, 3<<20, "ai-linux-x.iso")
	got, n, err := HashFile(context.Background(), iso, nil)
	if err != nil || got != want || n != 3<<20 {
		t.Fatalf("HashFile: %v %s %d", err, got, n)
	}
	for _, tc := range []struct{ file, content string }{
		{"ai-linux-x.iso.sha256", want + "  ai-linux-x.iso\n"},
		{"ai-linux-x.sha256", want + " *ai-linux-x.iso\n"},
		{"ai-linux-x.iso.sha256", strings.ToUpper(want) + "\n"},
		{"SHA256SUMS", strings.Repeat("0", 64) + "  other.iso\n" + want + "  ai-linux-x.iso\n"},
	} {
		os.Remove(filepath.Join(dir, "ai-linux-x.iso.sha256"))
		os.Remove(filepath.Join(dir, "ai-linux-x.sha256"))
		os.Remove(filepath.Join(dir, "SHA256SUMS"))
		os.WriteFile(filepath.Join(dir, tc.file), []byte(tc.content), 0o644)
		h, _, ok := SidecarSHA(iso)
		if !ok || !strings.EqualFold(h, want) {
			t.Fatalf("%s: sidecar not parsed (%v %s)", tc.file, ok, h)
		}
	}
	// 他のファイルのハッシュしか書かれていない SHA256SUMS は採用しない
	os.Remove(filepath.Join(dir, "SHA256SUMS"))
	os.WriteFile(filepath.Join(dir, "SHA256SUMS"), []byte(strings.Repeat("a", 64)+"  other.iso\n"), 0o644)
	os.Remove(filepath.Join(dir, "ai-linux-x.iso.sha256"))
	os.Remove(filepath.Join(dir, "ai-linux-x.sha256"))
	if _, _, ok := SidecarSHA(iso); ok {
		t.Fatal("hash for another file used")
	}
}

func TestFindISO(t *testing.T) {
	a, b := t.TempDir(), t.TempDir()
	if _, ok := FindISO([]string{a, b}); ok {
		t.Fatal("found in empty dirs")
	}
	mkISO(t, b, 2<<20, "random.iso")
	mkISO(t, b, 2<<20, "ai-linux-amd64.hybrid.iso")
	os.WriteFile(filepath.Join(b, "tiny.iso"), []byte("x"), 0o644)
	p, ok := FindISO([]string{a, b})
	if !ok || filepath.Base(p) != "ai-linux-amd64.hybrid.iso" {
		t.Fatalf("got %s %v", p, ok)
	}
	// 先に見つかったフォルダを優先
	mkISO(t, a, 2<<20, "other.iso")
	p, _ = FindISO([]string{a, b})
	if filepath.Base(p) != "other.iso" {
		t.Fatalf("dir priority: %s", p)
	}
}

func TestCheckISOLooksBootable(t *testing.T) {
	dir := t.TempDir()
	good, _ := mkISO(t, dir, 1<<20, "g.iso")
	if err := CheckISOLooksBootable(good); err != nil {
		t.Fatal(err)
	}
	bad := filepath.Join(dir, "b.iso")
	os.WriteFile(bad, make([]byte, 1<<20), 0o644)
	if err := CheckISOLooksBootable(bad); err == nil {
		t.Fatal("zeros accepted")
	}
	// ISO9660 だが isohybrid でない
	nh := make([]byte, 1<<20)
	copy(nh[0x8001:], "CD001")
	nhp := filepath.Join(dir, "n.iso")
	os.WriteFile(nhp, nh, 0o644)
	if err := CheckISOLooksBootable(nhp); err == nil || !strings.Contains(err.Error(), "isohybrid") {
		t.Fatalf("non-hybrid: %v", err)
	}
}

func TestAlignedBuf(t *testing.T) {
	for _, n := range []int{512, 4096, 4 << 20} {
		b := AlignedBuf(n, 4096)
		if len(b) != n || !isAligned(b, 4096) {
			t.Fatalf("bad buf %d", n)
		}
	}
}
