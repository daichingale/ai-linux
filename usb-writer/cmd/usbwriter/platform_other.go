//go:build !linux && !windows

package main

import (
	"errors"
	"os"
	"path/filepath"

	"ailinux/usbwriter/internal/drives"
	"ailinux/usbwriter/internal/job"
)

func platformList(img string) ([]drives.Disk, error) { return drives.List(img) }
func platformOpen(d drives.Disk) (*job.Target, error) {
	return nil, errors.New("このOSでは直接書き込みに対応していません(--to-file のみ)")
}
func isoSearchDirs() []string {
	exe, _ := os.Executable()
	home, _ := os.UserHomeDir()
	return []string{filepath.Dir(exe), filepath.Join(home, "Downloads")}
}
func main() { os.Exit(runCLI(os.Args[1:], os.Stdin, os.Stdout, os.Stderr)) }
