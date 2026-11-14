//go:build windows

package main

import (
	"os"
	"path/filepath"

	"golang.org/x/sys/windows"

	"ailinux/usbwriter/internal/drives"
	"ailinux/usbwriter/internal/job"
	"ailinux/usbwriter/internal/winraw"
)

var procAttachConsole = windows.NewLazySystemDLL("kernel32.dll").NewProc("AttachConsole")

func platformList(img string) ([]drives.Disk, error) { return winraw.List(img) }

func platformOpen(d drives.Disk) (*job.Target, error) {
	s, err := winraw.OpenForWrite(d)
	if err != nil {
		return nil, err
	}
	return &job.Target{Dev: s.Dev, Close: s.Close, Warning: s.Warning}, nil
}

func isoSearchDirs() []string {
	exe, _ := os.Executable()
	cwd, _ := os.Getwd()
	dirs := []string{filepath.Dir(exe), cwd}
	if p, err := windows.KnownFolderPath(windows.FOLDERID_Downloads, 0); err == nil {
		dirs = append(dirs, p)
	}
	if home, err := os.UserHomeDir(); err == nil {
		dirs = append(dirs, filepath.Join(home, "Downloads"))
	}
	return dirs
}

// 引数付きで起動されたらコマンドライン版(親のコンソールに出力)、引数なしならGUI。
func main() {
	if len(os.Args) > 1 {
		procAttachConsole.Call(^uintptr(0)) // ATTACH_PARENT_PROCESS(-1)
		if f, err := os.OpenFile("CONOUT$", os.O_WRONLY, 0); err == nil {
			os.Stdout, os.Stderr = f, f
		}
		if f, err := os.OpenFile("CONIN$", os.O_RDONLY, 0); err == nil {
			os.Stdin = f
		}
		os.Exit(runCLI(os.Args[1:], os.Stdin, os.Stdout, os.Stderr))
	}
	runGUI()
}
