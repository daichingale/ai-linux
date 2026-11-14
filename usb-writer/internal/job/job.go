// Package job は「ISOを検証 → 対象ディスクを再確認 → 書き込み → 読み戻し検証」の一連の流れ。
// OS固有の部分(列挙・開く)は関数として注入するので、Linux上のファイル製の偽ディスクでも同じ流れをテストできる。
package job

import (
	"context"
	"errors"
	"fmt"
	"os"
	"strings"

	"ailinux/usbwriter/internal/core"
	"ailinux/usbwriter/internal/drives"
)

// Target は書き込み先を開いた結果。Close は必ず呼ばれる。
type Target struct {
	Dev     core.Device
	Close   func()
	Warning string
}

type Params struct {
	ISO      string
	Disk     drives.Disk // ユーザーが選んだディスク
	Advanced bool        // 256GB超を許可
	PreHash  string      // 既に計算済みのISOのSHA-256(空なら Run 内で計算)
	List     func(imagePath string) ([]drives.Disk, error)
	Open     func(d drives.Disk) (*Target, error)
	Block    int
	Progress func(core.Progress)
	Notice   func(string) // 「ボリュームをロック中」などの状況メッセージ
}

type Result struct {
	SHA256   string
	Size     int64
	Sidecar  string // 照合に使った .sha256 ファイル名(なければ空)
	Warning  string
	Verified bool
}

func (p Params) notice(s string) {
	if p.Notice != nil {
		p.Notice(s)
	}
}

// Run は書き込みを実行する。ディスクに触る前にあらゆる確認を済ませ、途中で中断してもディスク以外は壊さない。
func Run(ctx context.Context, p Params) (res Result, err error) {
	st, err := os.Stat(p.ISO)
	if err != nil {
		return res, fmt.Errorf("ISOファイルを開けません: %w", err)
	}
	if st.Size() == 0 {
		return res, errors.New("ISOファイルが空です")
	}
	res.Size = st.Size()
	if err := core.CheckISOLooksBootable(p.ISO); err != nil {
		return res, err
	}

	// 1) ISO自身のチェックサム(書き込み前)
	p.notice("ISOファイルを確認しています…")
	want := p.PreHash
	if want == "" {
		want, _, err = core.HashFile(ctx, p.ISO, p.Progress)
		if err != nil {
			return res, err
		}
	}
	res.SHA256 = want
	if side, name, ok := core.SidecarSHA(p.ISO); ok {
		res.Sidecar = name
		if !strings.EqualFold(side, want) {
			return res, fmt.Errorf("ISOが壊れています。ISOの中身(%s…)が %s の記載(%s…)と一致しません。ダウンロードし直してください。USBメモリには何も書き込んでいません",
				want[:12], name, side[:12])
		}
	}

	// 2) 書き込み直前にディスクを再列挙して、選んだものと同一かつ条件を満たすことを確認(取り違え防止)
	p.notice("USBメモリを再確認しています…")
	all, err := p.List(p.ISO)
	if err != nil {
		return res, fmt.Errorf("ドライブ一覧を取得できません: %w", err)
	}
	var cur *drives.Disk
	for i := range all {
		if drives.SameDisk(all[i], p.Disk) {
			cur = &all[i]
			break
		}
	}
	if cur == nil {
		return res, errors.New("選んだUSBメモリが見つかりません(抜けたか、別のドライブに入れ替わりました)。一覧を更新して選び直してください")
	}
	if v := drives.Check(*cur, res.Size, p.Advanced); !v.OK {
		return res, fmt.Errorf("このドライブには書き込めません: %s", v.Reason)
	}

	// 3) 開く(ロック・マウント解除・パーティション表削除)
	p.notice("USBメモリを準備しています…")
	t, err := p.Open(*cur)
	if err != nil {
		return res, err
	}
	defer t.Close()
	res.Warning = t.Warning

	// 4) 書き込み
	src, err := os.Open(p.ISO)
	if err != nil {
		return res, fmt.Errorf("ISOファイルを開けません: %w", err)
	}
	defer src.Close()
	opts := core.Options{BlockSize: p.Block, WipeTail: true, OnProgress: p.Progress}
	got, err := core.WriteImage(ctx, src, res.Size, t.Dev, opts)
	if err != nil {
		return res, err
	}
	if !strings.EqualFold(got, want) {
		return res, errors.New("書き込み中にISOファイルの内容が変わりました。USBメモリの内容は不完全です。もう一度最初からやり直してください")
	}

	// 5) 読み戻して照合
	if err := core.VerifyImage(ctx, t.Dev, res.Size, want, opts); err != nil {
		return res, err
	}
	res.Verified = true
	return res, nil
}
