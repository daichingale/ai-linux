package main

import (
	"bufio"
	"context"
	"flag"
	"fmt"
	"io"
	"os"
	"os/signal"
	"strings"
	"time"

	"ailinux/usbwriter/internal/core"
	"ailinux/usbwriter/internal/drives"
	"ailinux/usbwriter/internal/job"
)

const version = "1.0.0"

// runCLI は全OS共通のコマンドライン版。戻り値は終了コード。
func runCLI(args []string, in io.Reader, out, errw io.Writer) int {
	fs := flag.NewFlagSet("usbwriter", flag.ContinueOnError)
	fs.SetOutput(errw)
	list := fs.Bool("list", false, "書き込み候補のUSBドライブと、除外したドライブの理由を表示")
	image := fs.String("image", "", "書き込むISOファイル(省略時は自動検出)")
	device := fs.String("device", "", "書き込み先(--list で表示される ID。Windows: \\\\.\\PhysicalDrive3 / Linux: /dev/sdb)")
	yes := fs.Bool("yes", false, "確認入力を省略(スクリプト用。通常は使わない)")
	advanced := fs.Bool("advanced", false, "256GBを超えるドライブも許可")
	toFile := fs.String("to-file", "", "テスト用: USBの代わりに通常ファイルへ書く(ドライブ検査なし)")
	block := fs.Int("block-mib", 4, "ブロックサイズ(MiB)")
	ver := fs.Bool("version", false, "バージョン表示")
	fs.Usage = func() {
		fmt.Fprintf(errw, "AI Linux USB Writer %s\n使い方: usbwriter [--list] [--image ISO --device ID] [--advanced] [--yes]\n", version)
		fs.PrintDefaults()
	}
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if *ver {
		fmt.Fprintln(out, "AI Linux USB Writer", version)
		return 0
	}
	img := *image
	if img == "" {
		if p, ok := core.FindISO(isoSearchDirs()); ok {
			img = p
		}
	}
	var imgSize int64
	if img != "" {
		if st, err := os.Stat(img); err == nil {
			imgSize = st.Size()
		}
	}

	if *list || (*device == "" && *toFile == "") {
		all, err := platformList(img)
		if err != nil {
			fmt.Fprintln(errw, "エラー:", err)
			return 1
		}
		ok, rej := drives.Eligible(all, imgSize, *advanced)
		fmt.Fprintf(out, "ISO: %s\n", orNone(img))
		fmt.Fprintln(out, "\n書き込める候補:")
		for _, d := range ok {
			fmt.Fprintf(out, "  %-24s %s\n", d.ID, d.Label())
		}
		if len(ok) == 0 {
			fmt.Fprintln(out, "  (なし)")
		}
		fmt.Fprintln(out, "\n除外したドライブ(安全のため選べません):")
		for _, r := range rej {
			fmt.Fprintf(out, "  %-24s %s … %s\n", r.Disk.ID, r.Disk.Label(), r.Reason)
		}
		if !*list {
			fmt.Fprintln(errw, "\n書き込むには --image と --device を指定してください。")
			return 2
		}
		return 0
	}
	if img == "" {
		fmt.Fprintln(errw, "エラー: ISOファイルが見つかりません。--image で指定してください")
		return 1
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	prog := func(p core.Progress) {
		fmt.Fprintf(out, "\r%s %5.1f%%  %s/%s  %s/s  残り%s   ", p.Phase, 100*float64(p.Done)/float64(max64(p.Total, 1)),
			core.HumanSize(p.Done), core.HumanSize(p.Total), core.HumanSize(int64(p.BytesPerSec)), p.ETA.Round(time.Second))
	}
	params := job.Params{ISO: img, Advanced: *advanced, Block: *block << 20, Progress: prog,
		Notice: func(s string) { fmt.Fprintln(out, "\n"+s) }}

	if *toFile != "" {
		size := (imgSize+(1<<20)-1)/(1<<20)*(1<<20) + 2<<20
		fake := drives.Disk{ID: *toFile, Number: 0, Model: "file", SizeBytes: size, SectorSize: 512, Bus: drives.BusUSB, Removable: true}
		params.Disk = fake
		params.List = func(string) ([]drives.Disk, error) { return []drives.Disk{fake}, nil }
		params.Open = func(d drives.Disk) (*job.Target, error) {
			fd, err := core.OpenFileDevice(*toFile, 512, true, d.SizeBytes)
			if err != nil {
				return nil, err
			}
			return &job.Target{Dev: fd, Close: func() { fd.Close() }}, nil
		}
	} else {
		all, err := platformList(img)
		if err != nil {
			fmt.Fprintln(errw, "エラー:", err)
			return 1
		}
		var sel *drives.Disk
		for i := range all {
			if all[i].ID == *device {
				sel = &all[i]
			}
		}
		if sel == nil {
			fmt.Fprintf(errw, "エラー: %q というドライブが見つかりません(--list で確認)\n", *device)
			return 1
		}
		if v := drives.Check(*sel, imgSize, *advanced); !v.OK {
			fmt.Fprintf(errw, "エラー: このドライブには書き込めません: %s\n", v.Reason)
			return 1
		}
		if !*yes {
			fmt.Fprintf(out, "\n%s\n  ↑ このUSBメモリの中身はすべて消えます。元に戻せません。\n続けるには ERASE と入力: ", sel.Label())
			line, _ := bufio.NewReader(in).ReadString('\n')
			if strings.TrimSpace(line) != "ERASE" {
				fmt.Fprintln(out, "中止しました。何も書き込んでいません。")
				return 1
			}
		}
		params.Disk, params.List, params.Open = *sel, platformList, platformOpen
	}

	res, err := job.Run(ctx, params)
	fmt.Fprintln(out)
	if err != nil {
		fmt.Fprintln(errw, "エラー:", err)
		return 1
	}
	if res.Warning != "" {
		fmt.Fprintln(out, "注意:", res.Warning)
	}
	src := "ISO自身のSHA-256"
	if res.Sidecar != "" {
		src = res.Sidecar + " と一致するISO"
	}
	fmt.Fprintf(out, "完了: 書き込み後に読み戻して照合しました(%s)。\nSHA-256 %s\n", src, res.SHA256)
	return 0
}

func orNone(s string) string {
	if s == "" {
		return "(見つかりません)"
	}
	return s
}

func max64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}
