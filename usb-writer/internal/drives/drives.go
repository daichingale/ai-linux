// Package drives は「書き込んでよいディスクか」を判定する。判定は OS 非依存の純粋な関数にして、
// 内蔵・システム・起動ディスクを絶対に出さないことをテストで固定する。
package drives

import (
	"fmt"
	"sort"
	"strings"
)

type Bus int

const (
	BusUnknown Bus = iota
	BusUSB
	BusSD
	BusMMC
	BusSATA
	BusATA
	BusNVMe
	BusSCSI
	BusSAS
	BusRAID
	BusVirtual
	BusOther
)

func (b Bus) String() string {
	return [...]string{"不明", "USB", "SD", "MMC", "SATA", "ATA", "NVMe", "SCSI", "SAS", "RAID", "仮想", "その他"}[b]
}

// Disk は列挙で得た物理ディスク1台の情報。
type Disk struct {
	ID         string // Windows: \\.\PHYSICALDRIVE2 / Linux: /dev/sdb
	Number     int
	Vendor     string
	Model      string
	Serial     string
	SizeBytes  int64
	SectorSize int
	Bus        Bus
	Removable  bool // メディアが取り外し可能と報告している
	Letters    []string
	IsSystem   bool // Windowsのあるディスク / ルートがあるディスク
	IsBoot     bool // 起動(ブート/ESP)に使われているディスク
	HasPage    bool // ページファイルがある
	HostsApp   bool // このアプリ自身、または書き込むISOが入っているディスク
	Mounted    bool // (Linux/macOS) マウント中のパーティションがある
}

const MaxDefaultBytes = 256 << 30 // これを超えるディスクは「上級者向け」を入れるまで出さない

type Verdict struct {
	OK     bool
	Reason string // OKでないときの理由(日本語)
}

func reject(f string, a ...any) Verdict { return Verdict{false, fmt.Sprintf(f, a...)} }

// Check は d が書き込み先として許されるかを返す。条件は厳しい順に判定する。
// 「USBバス(またはリムーバブルなSD/MMC)」以外は、どんな理由があっても許可しない。
func Check(d Disk, imageSize int64, advanced bool) Verdict {
	switch {
	case d.IsSystem:
		return reject("Windows(システム)が入っているディスクです")
	case d.IsBoot:
		return reject("起動に使われているディスクです")
	case d.HasPage:
		return reject("ページファイル(仮想メモリ)があるディスクです")
	case d.HostsApp:
		return reject("このアプリまたはISOが入っているディスクです")
	}
	switch d.Bus {
	case BusUSB:
	case BusSD, BusMMC:
		if !d.Removable {
			return reject("取り外し可能なカードとして認識されていません")
		}
	default:
		return reject("内蔵ディスクです(バス: %s)", d.Bus)
	}
	if d.Mounted {
		return reject("使用中(マウント中)です。先に取り外し(アンマウント)してください")
	}
	if d.SizeBytes <= 0 {
		return reject("メディアが入っていません")
	}
	if imageSize > 0 && d.SizeBytes < imageSize {
		return reject("容量が足りません(必要 %.1f GB)", float64(imageSize)/(1<<30))
	}
	if d.SizeBytes > MaxDefaultBytes && !advanced {
		return reject("容量が大きすぎます(256GB超)。外付けHDD/SSDの可能性があるため、上級者向けの設定を入れたときだけ表示します")
	}
	return Verdict{OK: true}
}

type Rejected struct {
	Disk   Disk
	Reason string
}

// Eligible は候補から書き込み可能なものだけを(ディスク番号順に)返し、除外したものと理由も返す。
func Eligible(all []Disk, imageSize int64, advanced bool) (ok []Disk, rejected []Rejected) {
	for _, d := range all {
		if v := Check(d, imageSize, advanced); v.OK {
			ok = append(ok, d)
		} else {
			rejected = append(rejected, Rejected{d, v.Reason})
		}
	}
	sort.Slice(ok, func(i, j int) bool { return ok[i].Number < ok[j].Number })
	return
}

func GB(n int64) string { return fmt.Sprintf("%.1f GB", float64(n)/(1<<30)) }

func (d Disk) Name() string {
	n := strings.TrimSpace(strings.TrimSpace(d.Vendor) + " " + strings.TrimSpace(d.Model))
	if n == "" {
		n = "USBドライブ"
	}
	return n
}

// Label は一覧・確認ダイアログに出す名前。ドライブ文字・型番・容量・ディスク番号を必ず含める。
func (d Disk) Label() string {
	l := ""
	if len(d.Letters) > 0 {
		l = strings.Join(d.Letters, " ") + "  "
	}
	return fmt.Sprintf("%s%s  %s  (ディスク %d)", l, d.Name(), GB(d.SizeBytes), d.Number)
}

// SameDisk は書き込み直前の再確認用: 選んだときと同じディスクか(別のものに入れ替わっていないか)。
func SameDisk(a, b Disk) bool {
	return a.ID == b.ID && a.Number == b.Number && a.SizeBytes == b.SizeBytes &&
		a.Model == b.Model && a.Vendor == b.Vendor && a.Serial == b.Serial && a.Bus == b.Bus
}
