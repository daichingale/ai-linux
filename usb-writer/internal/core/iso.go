package core

import (
	"bufio"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
)

var hexRe = regexp.MustCompile(`(?i)^[0-9a-f]{64}$`)

// ParseSHA256File は sha256sum 形式("<hex>  <name>" / "<hex> *<name>" / hexだけ)から、
// 指定ファイル名に対応するハッシュを取り出す。見つからなければ ok=false。
func ParseSHA256File(path, isoName string) (string, bool) {
	f, err := os.Open(path)
	if err != nil {
		return "", false
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	var only string
	n := 0
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) == 0 || !hexRe.MatchString(fields[0]) {
			continue
		}
		n++
		only = strings.ToLower(fields[0])
		if len(fields) >= 2 {
			name := strings.TrimPrefix(strings.Join(fields[1:], " "), "*")
			if strings.EqualFold(filepath.Base(name), isoName) {
				return only, true
			}
		}
	}
	if n == 1 && !strings.Contains(strings.TrimSpace(readFirst(path)), " ") {
		return only, true // hexだけのファイル
	}
	return "", false
}

func readFirst(path string) string {
	b, _ := os.ReadFile(path)
	return string(b)
}

// SidecarSHA は ISO と同じ場所の <iso>.sha256 / <iso の拡張子なし>.sha256 を探す。
func SidecarSHA(isoPath string) (string, string, bool) {
	name := filepath.Base(isoPath)
	for _, p := range []string{isoPath + ".sha256", strings.TrimSuffix(isoPath, filepath.Ext(isoPath)) + ".sha256", filepath.Join(filepath.Dir(isoPath), "SHA256SUMS")} {
		if _, err := os.Stat(p); err == nil {
			if h, ok := ParseSHA256File(p, name); ok {
				return h, p, true
			}
		}
	}
	return "", "", false
}

// FindISO は dirs を順に探して、AI Linux の ISO(ai-linux*.iso)を優先し、なければ最新の *.iso を返す。
func FindISO(dirs []string) (string, bool) {
	type cand struct {
		path string
		mod  int64
		pref bool
	}
	var cs []cand
	for _, d := range dirs {
		ents, err := os.ReadDir(d)
		if err != nil {
			continue
		}
		for _, e := range ents {
			n := strings.ToLower(e.Name())
			if e.IsDir() || !strings.HasSuffix(n, ".iso") {
				continue
			}
			st, err := e.Info()
			if err != nil || st.Size() < 1<<20 {
				continue
			}
			cs = append(cs, cand{filepath.Join(d, e.Name()), st.ModTime().UnixNano(), strings.HasPrefix(n, "ai-linux")})
		}
		if len(cs) > 0 { // 先に見つかった場所を優先(exeの隣 → ダウンロード)
			break
		}
	}
	if len(cs) == 0 {
		return "", false
	}
	sort.Slice(cs, func(i, j int) bool {
		if cs[i].pref != cs[j].pref {
			return cs[i].pref
		}
		return cs[i].mod > cs[j].mod
	})
	return cs[0].path, true
}

// CheckISOLooksBootable は先頭の簡単な目印(MBRの55AA または ISO9660)を確認する。無関係なファイルの書き込みを避けるため。
func CheckISOLooksBootable(path string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	head := make([]byte, 512)
	if _, err := f.ReadAt(head, 0); err != nil {
		return fmt.Errorf("ISOの先頭を読めません: %w", err)
	}
	mbr := head[510] == 0x55 && head[511] == 0xAA
	iso := make([]byte, 5)
	f.ReadAt(iso, 0x8001)
	if !mbr && string(iso) != "CD001" {
		return fmt.Errorf("ISOイメージではないようです(%s)", filepath.Base(path))
	}
	if !mbr {
		return fmt.Errorf("このISOはUSB用(isohybrid)ではありません。USBメモリでは起動できません")
	}
	return nil
}
