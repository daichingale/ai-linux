//go:build windows

package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/lxn/walk"
	. "github.com/lxn/walk/declarative"

	"ailinux/usbwriter/internal/core"
	"ailinux/usbwriter/internal/drives"
	"ailinux/usbwriter/internal/job"
)

type ui struct {
	mw        *walk.MainWindow
	isoEdit   *walk.LineEdit
	isoStatus *walk.Label
	combo     *walk.ComboBox
	driveInfo *walk.Label
	hidden    *walk.Label
	advanced  *walk.CheckBox
	writeBtn  *walk.PushButton
	cancelBtn *walk.PushButton
	pickBtn   *walk.PushButton
	refBtn    *walk.PushButton
	bar       *walk.ProgressBar
	status    *walk.Label

	iso      string
	isoSize  int64
	isoHash  string // 空ならまだ計算中/未計算
	isoBad   bool   // sidecar と不一致
	hashStop context.CancelFunc

	disks   []drives.Disk
	labels  []string
	busy    bool
	cancel  context.CancelFunc
	elapsed time.Time
}

func runGUI() {
	u := &ui{}
	err := MainWindow{
		AssignTo: &u.mw,
		Title:    "AI Linux USB書き込みツール",
		MinSize:  Size{Width: 600, Height: 560},
		Size:     Size{Width: 640, Height: 600},
		Layout:   VBox{Margins: Margins{Left: 16, Top: 12, Right: 16, Bottom: 12}, Spacing: 10},
		Children: []Widget{
			Label{Text: "AI Linux をUSBメモリに書き込みます", Font: Font{PointSize: 14, Bold: true}},
			GroupBox{Title: "① ISOファイル", Layout: VBox{}, Children: []Widget{
				Composite{Layout: HBox{MarginsZero: true}, Children: []Widget{
					LineEdit{AssignTo: &u.isoEdit, ReadOnly: true},
					PushButton{AssignTo: &u.pickBtn, Text: "選択…", OnClicked: u.pickISO},
				}},
				Label{AssignTo: &u.isoStatus, Text: "ISOを探しています…"},
			}},
			GroupBox{Title: "② USBメモリ", Layout: VBox{}, Children: []Widget{
				Composite{Layout: HBox{MarginsZero: true}, Children: []Widget{
					ComboBox{AssignTo: &u.combo, OnCurrentIndexChanged: u.driveChanged},
					PushButton{AssignTo: &u.refBtn, Text: "更新", OnClicked: func() { u.refresh(true) }},
				}},
				Label{AssignTo: &u.driveInfo, Text: ""},
				CheckBox{AssignTo: &u.advanced, Text: "上級者向け: 256GBを超えるドライブも表示する(外付けHDD/SSDを消す危険があります)",
					OnCheckedChanged: func() { u.refresh(true) }},
				Label{AssignTo: &u.hidden, Text: "", TextColor: walk.RGB(110, 110, 110)},
			}},
			VSpacer{Size: 4},
			PushButton{AssignTo: &u.writeBtn, Text: "書き込む", Font: Font{PointSize: 18, Bold: true},
				MinSize: Size{Height: 64}, Enabled: false, OnClicked: u.start},
			ProgressBar{AssignTo: &u.bar, MinValue: 0, MaxValue: 1000},
			Label{AssignTo: &u.status, Text: "ISOとUSBメモリを選ぶと「書き込む」を押せます。"},
			PushButton{AssignTo: &u.cancelBtn, Text: "中止", Enabled: false, OnClicked: func() {
				if u.cancel != nil {
					u.cancel()
				}
			}},
			Label{TextColor: walk.RGB(90, 90, 90), Text: "・書き込み中にWindowsが「フォーマットしますか?」と出しても「キャンセル」を押してください。\r\n" +
				"・USBメモリ内のデータはすべて消えます。内蔵ディスクや起動中のドライブは安全のため表示されません。\r\n" +
				"・書き込み後に読み戻して照合します。通信は一切行いません。"},
		},
	}.Create()
	if err != nil {
		walk.MsgBox(nil, "起動エラー", err.Error(), walk.MsgBoxIconError)
		os.Exit(1)
	}
	u.mw.SetSize(walk.Size{Width: 640, Height: 600})
	if p, ok := core.FindISO(isoSearchDirs()); ok {
		u.setISO(p)
	} else {
		u.isoStatus.SetText("ISOが見つかりません。「選択…」で選んでください(exeと同じフォルダかダウンロードに置くと自動で見つかります)")
	}
	u.refresh(true)
	go func() { // USBの抜き差しを数秒おきに反映
		for range time.Tick(3 * time.Second) {
			u.mw.Synchronize(func() {
				if !u.busy {
					u.refresh(false)
				}
			})
		}
	}()
	u.mw.Run()
}

func (u *ui) pickISO() {
	dlg := walk.FileDialog{Title: "ISOファイルを選択", Filter: "ISOイメージ (*.iso)|*.iso|すべてのファイル (*.*)|*.*"}
	if ok, _ := dlg.ShowOpen(u.mw); ok {
		u.setISO(dlg.FilePath)
	}
}

func (u *ui) setISO(p string) {
	if u.hashStop != nil {
		u.hashStop()
	}
	u.iso, u.isoHash, u.isoBad, u.isoSize = p, "", false, 0
	u.isoEdit.SetText(p)
	st, err := os.Stat(p)
	if err != nil {
		u.isoStatus.SetText("ISOを開けません: " + err.Error())
		u.iso = ""
		u.updateButtons()
		return
	}
	u.isoSize = st.Size()
	if err := core.CheckISOLooksBootable(p); err != nil {
		u.isoStatus.SetText("【注意】" + err.Error())
		u.iso = ""
		u.updateButtons()
		return
	}
	ctx, cancel := context.WithCancel(context.Background())
	u.hashStop = cancel
	u.isoStatus.SetText(fmt.Sprintf("%s  ・ チェックサムを確認中…", core.HumanSize(u.isoSize)))
	u.refresh(true)
	go func() {
		h, _, err := core.HashFile(ctx, p, func(pr core.Progress) {
			u.mw.Synchronize(func() {
				if ctx.Err() == nil {
					u.isoStatus.SetText(fmt.Sprintf("%s  ・ チェックサムを確認中… %d%%", core.HumanSize(u.isoSize), 100*pr.Done/max64(pr.Total, 1)))
				}
			})
		})
		u.mw.Synchronize(func() {
			if ctx.Err() != nil || p != u.iso {
				return
			}
			if err != nil {
				u.isoStatus.SetText("ISOを読めません: " + err.Error())
				u.iso = ""
				u.updateButtons()
				return
			}
			u.isoHash = h
			msg := fmt.Sprintf("%s  ・ SHA-256 %s…", core.HumanSize(u.isoSize), h[:12])
			if side, name, ok := core.SidecarSHA(p); ok {
				if strings.EqualFold(side, h) {
					msg += fmt.Sprintf("  【一致】%s", name)
				} else {
					u.isoBad = true
					msg = fmt.Sprintf("【注意】ISOが壊れています(%s と一致しません)。ダウンロードし直してください", name)
				}
			} else {
				msg += "  (照合用の .sha256 なし)"
			}
			u.isoStatus.SetText(msg)
			u.updateButtons()
		})
	}()
}

func (u *ui) imageSize() int64 { return u.isoSize }

// refresh はUSB一覧を作り直す。force=false のときは内容が変わったときだけ。
func (u *ui) refresh(force bool) {
	all, err := platformList(u.iso)
	if err != nil {
		u.driveInfo.SetText("ドライブ一覧を取得できません: " + err.Error())
		return
	}
	ok, rej := drives.Eligible(all, u.imageSize(), u.advanced.Checked())
	labels := make([]string, len(ok))
	for i, d := range ok {
		labels[i] = d.Label()
	}
	if !force && strings.Join(labels, "\n") == strings.Join(u.labels, "\n") {
		return
	}
	var cur *drives.Disk
	if i := u.combo.CurrentIndex(); i >= 0 && i < len(u.disks) {
		c := u.disks[i]
		cur = &c
	}
	u.disks, u.labels = ok, labels
	u.combo.SetModel(labels)
	idx := -1
	if cur != nil {
		for i := range ok {
			if drives.SameDisk(ok[i], *cur) {
				idx = i
			}
		}
	}
	if idx < 0 && len(ok) == 1 {
		idx = 0 // 候補が1本ならそれを選んでおく(書き込み前の確認ダイアログは必ず出る)
	}
	u.combo.SetCurrentIndex(idx)
	if len(ok) == 0 {
		u.driveInfo.SetText("USBメモリが見つかりません。差し込んでから「更新」を押してください。")
	} else if idx < 0 {
		u.driveInfo.SetText("書き込むUSBメモリを選んでください。")
	}
	var hs []string
	for _, r := range rej {
		hs = append(hs, fmt.Sprintf("ディスク%d(%s): %s", r.Disk.Number, r.Disk.Name(), r.Reason))
	}
	if len(hs) > 0 {
		u.hidden.SetText("表示していないドライブ:  " + strings.Join(hs, " / "))
	} else {
		u.hidden.SetText("")
	}
	u.updateButtons()
}

func (u *ui) selected() *drives.Disk {
	i := u.combo.CurrentIndex()
	if i < 0 || i >= len(u.disks) {
		return nil
	}
	d := u.disks[i]
	return &d
}

func (u *ui) driveChanged() {
	if d := u.selected(); d != nil {
		u.driveInfo.SetText(fmt.Sprintf("選択中: %s ・ %s ・ ディスク%d", d.Label(), d.Bus, d.Number))
	}
	u.updateButtons()
}

func (u *ui) updateButtons() {
	ready := !u.busy && u.iso != "" && u.isoHash != "" && !u.isoBad && u.selected() != nil
	u.writeBtn.SetEnabled(ready)
	u.pickBtn.SetEnabled(!u.busy)
	u.refBtn.SetEnabled(!u.busy)
	u.combo.SetEnabled(!u.busy)
	u.advanced.SetEnabled(!u.busy)
	u.cancelBtn.SetEnabled(u.busy)
	if !u.busy {
		switch {
		case u.iso == "":
		case u.isoBad:
			u.status.SetText("ISOが壊れているため書き込めません。")
		case u.isoHash == "":
			u.status.SetText("ISOを確認しています…")
		case u.selected() == nil:
			u.status.SetText("USBメモリを選ぶと「書き込む」を押せます。")
		default:
			u.status.SetText("準備OK。「書き込む」を押してください。")
		}
	}
}

func (u *ui) start() {
	d := u.selected()
	if d == nil || u.iso == "" {
		return
	}
	msg := fmt.Sprintf("次のUSBメモリの中身は【すべて消えます】。\r\n\r\n    %s\r\n\r\nこの操作は元に戻せません。\r\n本当に書き込みますか?", d.Label())
	if walk.MsgBox(u.mw, "書き込みの確認", msg, walk.MsgBoxYesNo|walk.MsgBoxIconWarning|walk.MsgBoxDefButton2) != walk.DlgCmdYes {
		u.status.SetText("中止しました。何も書き込んでいません。")
		return
	}
	ctx, cancel := context.WithCancel(context.Background())
	u.cancel, u.busy, u.elapsed = cancel, true, time.Now()
	u.updateButtons()
	u.bar.SetValue(0)
	p := job.Params{
		ISO: u.iso, Disk: *d, Advanced: u.advanced.Checked(), PreHash: u.isoHash,
		List: platformList, Open: platformOpen,
		Progress: func(pr core.Progress) {
			u.mw.Synchronize(func() {
				if !u.busy {
					return
				}
				// 全体を 書き込み 50% + 検証 50% として1本のバーにする
				frac := float64(pr.Done) / float64(max64(pr.Total, 1))
				switch pr.Phase {
				case core.PhaseWrite:
					frac = frac * 0.5
				case core.PhaseVerify:
					frac = 0.5 + frac*0.5
				default:
					frac = 0
				}
				u.bar.SetValue(int(frac * 1000))
				u.status.SetText(fmt.Sprintf("%s中… %d%%  %s/s  残り約%s", pr.Phase,
					100*pr.Done/max64(pr.Total, 1), core.HumanSize(int64(pr.BytesPerSec)), fmtDur(pr.ETA)))
			})
		},
		Notice: func(s string) { u.mw.Synchronize(func() { u.status.SetText(s) }) },
	}
	go func() {
		res, err := job.Run(ctx, p)
		u.mw.Synchronize(func() {
			u.busy = false
			u.bar.SetValue(0)
			u.updateButtons()
			u.refresh(true)
			switch {
			case err == core.ErrCanceled:
				u.status.SetText("中断しました。USBメモリは不完全な状態です(もう一度書き込めば使えます)。")
				walk.MsgBox(u.mw, "中断", "書き込みを中断しました。\r\nUSBメモリは途中の状態なので、起動には使えません。もう一度書き込んでください。", walk.MsgBoxIconInformation)
			case err != nil:
				u.status.SetText("失敗しました。")
				walk.MsgBox(u.mw, "書き込みに失敗しました", err.Error(), walk.MsgBoxIconError)
			default:
				how := "ISO自身のSHA-256"
				if res.Sidecar != "" {
					how = res.Sidecar + " と一致するISO"
				}
				u.status.SetText(fmt.Sprintf("完了(%s)。", fmtDur(time.Since(u.elapsed))))
				extra := ""
				if res.Warning != "" {
					extra = "\r\n\r\n注意: " + res.Warning
				}
				walk.MsgBox(u.mw, "完了", fmt.Sprintf("書き込みが完了しました。\r\n\r\n書き込み後に読み戻して照合し、%s と一致することを確認しました。\r\n\r\n"+
					"このあとの手順:\r\n1. 「フォーマットしますか?」と出たら『キャンセル』\r\n2. USBメモリを「安全に取り外す」\r\n3. PCを再起動し、起動メニュー(F12/Esc/F2など)でUSBを選ぶ%s", how, extra), walk.MsgBoxIconInformation)
			}
		})
	}()
}

func fmtDur(d time.Duration) string {
	d = d.Round(time.Second)
	if d < time.Minute {
		return fmt.Sprintf("%d秒", int(d.Seconds()))
	}
	return fmt.Sprintf("%d分%02d秒", int(d.Minutes()), int(d.Seconds())%60)
}

var _ = filepath.Join
