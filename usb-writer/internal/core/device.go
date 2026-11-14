package core

import (
	"fmt"
	"io"
	"os"
	"sync"
)

// Device は書き込み先(USBメモリの生ディスク)。実機では Windows の物理ドライブ、テストではファイルが入る。
// WriteAt/ReadAt は「オフセット・長さ・メモリアドレスがすべてセクタ境界」の呼び出しだけを受け付ける。
type Device interface {
	io.WriterAt
	io.ReaderAt
	Sync() error
	Size() int64
	SectorSize() int
	Close() error
}

// FileDevice は通常のファイル/ブロックデバイスを Device として扱う(Linux・macOSのCLIとテスト用)。
// Strict のとき、NO_BUFFERING と同じ「セクタ境界でなければ失敗」という制約を再現する。
type FileDevice struct {
	mu     sync.Mutex
	f      *os.File
	size   int64
	sector int
	Strict bool
	// 故障注入(テスト用): 指定オフセットを含む書き込みで1バイト化ける / 指定回数目の書き込みで失敗
	CorruptAt int64
	FailAfter int
	writes    int
}

func OpenFileDevice(path string, sector int, strict bool, create int64) (*FileDevice, error) {
	return OpenFileDeviceFlags(path, sector, strict, create, 0)
}

// OpenFileDeviceFlags は extra(Linuxの O_DIRECT|O_SYNC など)を open フラグに足す。
func OpenFileDeviceFlags(path string, sector int, strict bool, create int64, extra int) (*FileDevice, error) {
	flag := os.O_RDWR | extra
	if create > 0 {
		flag |= os.O_CREATE
	}
	f, err := os.OpenFile(path, flag, 0o600)
	if err != nil {
		return nil, err
	}
	size := create
	if create > 0 {
		if err := f.Truncate(create); err != nil {
			f.Close()
			return nil, err
		}
	} else if size, err = f.Seek(0, io.SeekEnd); err != nil {
		f.Close()
		return nil, err
	}
	return &FileDevice{f: f, size: size, sector: sector, Strict: strict, CorruptAt: -1}, nil
}

func (d *FileDevice) check(n int, off int64, p []byte) error {
	if !d.Strict {
		return nil
	}
	s := int64(d.sector)
	if off%s != 0 || int64(n)%s != 0 {
		return fmt.Errorf("セクタ境界ではない入出力です(offset=%d len=%d)", off, n)
	}
	if len(p) > 0 && !isAligned(p, 4096) {
		return fmt.Errorf("メモリがアラインされていません")
	}
	return nil
}

func (d *FileDevice) WriteAt(p []byte, off int64) (int, error) {
	if err := d.check(len(p), off, p); err != nil {
		return 0, err
	}
	d.mu.Lock()
	d.writes++
	w := d.writes
	d.mu.Unlock()
	if d.FailAfter > 0 && w > d.FailAfter {
		return 0, fmt.Errorf("デバイスの書き込みエラー(試験用)")
	}
	if off+int64(len(p)) > d.size {
		return 0, fmt.Errorf("デバイスの終端を超える書き込みです")
	}
	if d.CorruptAt >= off && d.CorruptAt < off+int64(len(p)) {
		q := append([]byte(nil), p...)
		q[d.CorruptAt-off] ^= 0xFF
		return d.f.WriteAt(q, off)
	}
	return d.f.WriteAt(p, off)
}

func (d *FileDevice) ReadAt(p []byte, off int64) (int, error) {
	if err := d.check(len(p), off, p); err != nil {
		return 0, err
	}
	return d.f.ReadAt(p, off)
}

func (d *FileDevice) Sync() error     { return d.f.Sync() }
func (d *FileDevice) Size() int64     { return d.size }
func (d *FileDevice) SectorSize() int { return d.sector }
func (d *FileDevice) Close() error    { return d.f.Close() }
