//go:build linux

package main

import (
	"os"
	"path/filepath"
	"syscall"

	"ailinux/usbwriter/internal/core"
	"ailinux/usbwriter/internal/drives"
	"ailinux/usbwriter/internal/job"
)

func platformList(img string) ([]drives.Disk, error) { return drives.List(img) }

// Linux では O_DIRECT|O_SYNC で開き、読み戻しがページキャッシュではなくデバイスから返るようにする。
func platformOpen(d drives.Disk) (*job.Target, error) {
	fd, err := core.OpenFileDeviceFlags(d.ID, d.SectorSize, true, 0, syscall.O_DIRECT|syscall.O_SYNC)
	if err != nil {
		return nil, err
	}
	return &job.Target{Dev: fd, Close: func() { fd.Close() }}, nil
}

func isoSearchDirs() []string {
	exe, _ := os.Executable()
	home, _ := os.UserHomeDir()
	cwd, _ := os.Getwd()
	return []string{filepath.Dir(exe), cwd, filepath.Join(home, "Downloads"), filepath.Join(home, "ダウンロード")}
}

func main() { os.Exit(runCLI(os.Args[1:], os.Stdin, os.Stdout, os.Stderr)) }
