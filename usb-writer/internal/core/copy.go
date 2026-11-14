package core

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"time"
)

type Phase int

const (
	PhaseHash   Phase = iota // ISOのチェックサム確認
	PhaseWrite               // 書き込み
	PhaseVerify              // 読み戻しの照合
)

func (p Phase) String() string {
	return [...]string{"ISOの確認", "書き込み", "検証"}[p]
}

type Progress struct {
	Phase       Phase
	Done, Total int64
	BytesPerSec float64
	ETA         time.Duration
}

type Options struct {
	BlockSize  int  // 既定 4MiB。セクタ・4KiBの倍数に切り上げる
	WipeTail   bool // 末尾1MiBをゼロにする(古いGPTのバックアップ領域を消す)
	OnProgress func(Progress)
}

const DefaultBlock = 4 << 20
const tailWipe = 1 << 20

var ErrCanceled = errors.New("中断しました")

func blockSize(o Options, sector int) int {
	b := o.BlockSize
	if b <= 0 {
		b = DefaultBlock
	}
	m := int64(sector)
	if m < 4096 {
		m = 4096
	}
	return int(roundUp(int64(b), m))
}

// meter は速度(直近の窓)と残り時間を出す。更新は 200ms 以上あけて呼び出し側に返す。
type meter struct {
	start, last time.Time
	lastDone    int64
	speed       float64
	phase       Phase
	total       int64
	cb          func(Progress)
}

func newMeter(ph Phase, total int64, cb func(Progress)) *meter {
	now := time.Now()
	return &meter{start: now, last: now, phase: ph, total: total, cb: cb}
}

func (m *meter) tick(done int64, force bool) {
	if m.cb == nil {
		return
	}
	now := time.Now()
	dt := now.Sub(m.last)
	if !force && dt < 200*time.Millisecond {
		return
	}
	if dt > 0 && done > m.lastDone {
		inst := float64(done-m.lastDone) / dt.Seconds()
		if m.speed == 0 {
			m.speed = inst
		} else {
			m.speed = m.speed*0.7 + inst*0.3
		}
	}
	m.last, m.lastDone = now, done
	var eta time.Duration
	if m.speed > 1 && m.total > done {
		eta = time.Duration(float64(m.total-done) / m.speed * float64(time.Second))
	}
	m.cb(Progress{Phase: m.phase, Done: done, Total: m.total, BytesPerSec: m.speed, ETA: eta})
}

// HashFile はファイルの SHA-256 を計算する(進捗付き・中断可)。
func HashFile(ctx context.Context, path string, cb func(Progress)) (string, int64, error) {
	f, err := os.Open(path)
	if err != nil {
		return "", 0, fmt.Errorf("ISOを開けません: %w", err)
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		return "", 0, err
	}
	h := sha256.New()
	buf := make([]byte, 4<<20)
	m := newMeter(PhaseHash, st.Size(), cb)
	var done int64
	for {
		if ctx.Err() != nil {
			return "", 0, ErrCanceled
		}
		n, err := f.Read(buf)
		if n > 0 {
			h.Write(buf[:n])
			done += int64(n)
			m.tick(done, false)
		}
		if err == io.EOF {
			break
		}
		if err != nil {
			return "", 0, fmt.Errorf("ISOの読み込みに失敗しました: %w", err)
		}
	}
	m.tick(done, true)
	return hex.EncodeToString(h.Sum(nil)), st.Size(), nil
}

type chunk struct {
	buf []byte // セクタ境界に揃えた長さ(末尾はゼロ埋め)
	off int64
}

// WriteImage は src(ISO)を dev の先頭から生のまま書く(dd方式)。
// 読み込みと書き込みを重ねて(最大3ブロック先読み)、デバイスを遊ばせない。
// 書き込んだバイト列の SHA-256(ISOそのもの。末尾のゼロ埋めは含めない)を返す。
func WriteImage(ctx context.Context, src io.ReaderAt, srcSize int64, dev Device, o Options) (string, error) {
	if srcSize <= 0 {
		return "", errors.New("ISOが空です")
	}
	sector := dev.SectorSize()
	if sector <= 0 {
		sector = 512
	}
	if srcSize > dev.Size() {
		return "", fmt.Errorf("USBメモリの容量が足りません(ISO %s / USB %s)", HumanSize(srcSize), HumanSize(dev.Size()))
	}
	bs := blockSize(o, sector)
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()

	pool := make(chan []byte, 3)
	for i := 0; i < 3; i++ {
		pool <- AlignedBuf(bs, 4096)
	}
	ready := make(chan chunk, 3)
	hashc := make(chan string, 1)
	rerr := make(chan error, 1)

	go func() { // 読み手: ISO → バッファ(+ハッシュ)
		defer close(ready)
		h := sha256.New()
		var off int64
		for off < srcSize {
			var buf []byte
			select {
			case buf = <-pool:
			case <-ctx.Done():
				return
			}
			want := int64(bs)
			if srcSize-off < want {
				want = srcSize - off
			}
			n, err := src.ReadAt(buf[:want], off)
			if int64(n) < want && (err == nil || err == io.EOF) {
				err = io.ErrUnexpectedEOF
			}
			if int64(n) == want {
				err = nil
			}
			if err != nil {
				rerr <- fmt.Errorf("ISOの読み込みに失敗しました(位置 %d): %w", off, err)
				return
			}
			h.Write(buf[:want])
			padded := roundUp(want, int64(sector))
			for i := want; i < padded; i++ {
				buf[i] = 0
			}
			select {
			case ready <- chunk{buf[:padded], off}:
			case <-ctx.Done():
				return
			}
			off += want
		}
		hashc <- hex.EncodeToString(h.Sum(nil))
	}()

	m := newMeter(PhaseWrite, srcSize, o.OnProgress)
	var done int64
	for c := range ready {
		if ctx.Err() != nil {
			break
		}
		n, err := dev.WriteAt(c.buf, c.off)
		if err == nil && n != len(c.buf) {
			err = io.ErrShortWrite
		}
		if err != nil {
			cancel()
			return "", fmt.Errorf("USBメモリへの書き込みに失敗しました(位置 %s): %w", HumanSize(c.off), err)
		}
		done += int64(len(c.buf))
		if done > srcSize {
			done = srcSize
		}
		m.tick(done, false)
		pool <- c.buf[:cap(c.buf)]
	}
	select {
	case err := <-rerr:
		return "", err
	default:
	}
	if err := ctx.Err(); err != nil {
		return "", ErrCanceled
	}
	var sum string
	select {
	case sum = <-hashc:
	default:
		return "", errors.New("内部エラー: 読み込みが完了しませんでした")
	}
	if o.WipeTail {
		off := dev.Size() - tailWipe
		if off >= roundUp(srcSize, int64(sector)) && off%int64(sector) == 0 {
			z := AlignedBuf(tailWipe, 4096)
			if _, err := dev.WriteAt(z, off); err != nil {
				return "", fmt.Errorf("末尾の初期化に失敗しました: %w", err)
			}
		}
	}
	if err := dev.Sync(); err != nil {
		return "", fmt.Errorf("書き込みの確定(フラッシュ)に失敗しました: %w", err)
	}
	m.tick(srcSize, true)
	return sum, nil
}

// VerifyImage は dev の先頭 size バイトを読み戻して SHA-256 を計算し、want と比べる。
func VerifyImage(ctx context.Context, dev Device, size int64, want string, o Options) error {
	sector := dev.SectorSize()
	if sector <= 0 {
		sector = 512
	}
	bs := blockSize(o, sector)
	buf := AlignedBuf(bs, 4096)
	h := sha256.New()
	m := newMeter(PhaseVerify, size, o.OnProgress)
	var off int64
	for off < size {
		if ctx.Err() != nil {
			return ErrCanceled
		}
		want := roundUp(minI64(int64(bs), size-off), int64(sector))
		n, err := dev.ReadAt(buf[:want], off)
		if int64(n) < want && err == nil {
			err = io.ErrUnexpectedEOF
		}
		if int64(n) == want {
			err = nil
		}
		if err != nil {
			return fmt.Errorf("USBメモリの読み戻しに失敗しました(位置 %s): %w", HumanSize(off), err)
		}
		use := minI64(int64(bs), size-off)
		h.Write(buf[:use])
		off += use
		m.tick(off, false)
	}
	m.tick(size, true)
	got := hex.EncodeToString(h.Sum(nil))
	if got != want {
		return fmt.Errorf("検証に失敗: 書き込んだ内容がISOと一致しません(ISO %s… / USB %s…)。USBメモリの故障の可能性があります", want[:12], got[:12])
	}
	return nil
}

func minI64(a, b int64) int64 {
	if a < b {
		return a
	}
	return b
}

func HumanSize(n int64) string {
	const g = 1 << 30
	switch {
	case n >= g:
		return fmt.Sprintf("%.1f GB", float64(n)/g)
	case n >= 1<<20:
		return fmt.Sprintf("%.0f MB", float64(n)/(1<<20))
	default:
		return fmt.Sprintf("%d KB", n>>10)
	}
}
